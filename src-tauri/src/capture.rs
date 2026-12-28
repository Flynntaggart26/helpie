//! One-shot Windows Graphics Capture support for the desktop shell.
//!
//! The system picker is opened only in response to an authenticated request
//! from the Python backend. The selected item is captured once and encoded in
//! memory; no frame is written to disk or logged.

use std::error::Error;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, SyncSender};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use windows_capture::capture::{Context, GraphicsCaptureApiHandler};
use windows_capture::frame::Frame;
use windows_capture::graphics_capture_api::InternalCaptureControl;
use windows_capture::graphics_capture_picker::GraphicsCapturePicker;
use windows_capture::monitor::Monitor;
use windows_capture::settings::{
    ColorFormat, CursorCaptureSettings, DirtyRegionSettings, DrawBorderSettings,
    MinimumUpdateIntervalSettings, SecondaryWindowSettings, Settings,
};

const MAX_PIXELS: u64 = 16 * 1024 * 1024;

#[cfg(test)]
mod gate_tests {
    use super::{valid_dimensions, CaptureGate, MAX_PIXELS};
    use std::sync::atomic::Ordering;

    #[test]
    fn rejects_parallel_and_cancels_without_reusing_old_frames() {
        let gate = CaptureGate::default();
        gate.open();
        let generation = gate.generation();
        let first = gate.begin(generation).expect("first request");
        assert!(gate.begin(generation).is_none());
        gate.cancel();
        assert!(first.cancelled.load(Ordering::Acquire));
        assert!(gate.begin(gate.generation()).is_none());
        drop(first);
        assert!(gate.begin(generation).is_none());
        let second = gate.begin(gate.generation()).expect("next request");
        assert!(!second.cancelled.load(Ordering::Acquire));
    }

    #[test]
    fn close_reopen_rejects_delayed_requests_and_cancels_old_permits() {
        let gate = CaptureGate::default();
        gate.open();
        let old_generation = gate.generation();
        let permit = gate.begin(old_generation).unwrap();
        gate.close();
        gate.open();
        assert!(permit.is_cancelled());
        drop(permit);
        assert!(gate.begin(old_generation).is_none());
        assert!(gate.begin(gate.generation()).is_some());
    }

    #[test]
    fn delayed_consent_cancel_cannot_cancel_a_new_generation() {
        let gate = CaptureGate::default();
        gate.open();
        let old_generation = gate.generation();
        gate.cancel_generation(old_generation);
        let current = gate.begin(gate.generation()).unwrap();
        gate.cancel_generation(old_generation);
        assert!(!current.is_cancelled());
    }

    #[test]
    fn timed_out_worker_keeps_gate_until_it_drains() {
        use std::sync::mpsc;
        use std::time::{Duration, Instant};
        let gate = CaptureGate::default();
        gate.open();
        let permit = gate.begin(gate.generation()).unwrap();
        let (release, wait) = mpsc::channel();
        let (started, started_rx) = mpsc::channel();
        let start = Instant::now();
        let result = permit.run_bounded(Duration::from_millis(500), move |_| {
            let _ = started.send(());
            let _ = wait.recv();
            Ok(())
        });
        assert!(result.is_err());
        assert!(start.elapsed() < Duration::from_secs(2));
        started_rx.recv_timeout(Duration::from_secs(1)).unwrap();
        drop(permit);
        assert!(gate.begin(gate.generation()).is_none());
        release.send(()).unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while gate.begin(gate.generation()).is_none() {
            assert!(Instant::now() < deadline);
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[test]
    fn rejects_invalid_and_oversized_dimensions() {
        assert!(!valid_dimensions(0, 10));
        assert!(!valid_dimensions(-1, 10));
        assert!(valid_dimensions(4096, (MAX_PIXELS / 4096) as i32));
        assert!(!valid_dimensions(4096, (MAX_PIXELS / 4096 + 1) as i32));
    }
}

#[cfg(test)]
#[test]
#[ignore = "requires the interactive Windows equation fixture"]
fn capture_equation_fixture() {
    use std::ffi::c_void;
    use windows_capture::settings::GraphicsCaptureItemType;
    use windows_capture::window::Window;

    // Preserve the HRESULT that windows-capture otherwise reduces to ItemConvertFailed.
    struct ProbeWindow(Window, mpsc::Sender<i32>);
    impl TryInto<GraphicsCaptureItemType> for ProbeWindow {
        type Error = String;
        fn try_into(self) -> Result<GraphicsCaptureItemType, Self::Error> {
            let result: Result<GraphicsCaptureItemType, _> = self.0.try_into();
            let code = result.as_ref().err().map_or(0, |error| error.code().0);
            let _ = self.1.send(code);
            result.map_err(|error| error.to_string())
        }
    }
    #[link(name = "user32")]
    extern "system" {
        fn IsWindowVisible(hwnd: *mut c_void) -> i32;
        fn IsIconic(hwnd: *mut c_void) -> i32;
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn ProcessIdToSessionId(pid: u32, session: *mut u32) -> i32;
        fn GetLastError() -> u32;
        fn GetCurrentProcessId() -> u32;
    }
    #[link(name = "dwmapi")]
    extern "system" {
        fn DwmGetWindowAttribute(
            hwnd: *mut c_void,
            attr: u32,
            value: *mut c_void,
            size: u32,
        ) -> i32;
    }
    let pid: u32 = std::env::var("HELPIE_FIXTURE_PID")
        .unwrap()
        .parse()
        .unwrap();
    let window = Window::from_name(&format!("Helpie equation fixture {pid}")).unwrap();
    assert_eq!(window.process_id().unwrap(), pid);
    let hwnd = window.as_raw_hwnd();
    let (mut session, mut cloaked) = (0, 0u32);
    let (visible, iconic, session_ok, session_error, current_session, dwm_hr) = unsafe {
        let visible = IsWindowVisible(hwnd);
        let iconic = IsIconic(hwnd);
        let session_ok = ProcessIdToSessionId(pid, &mut session);
        let session_error = if session_ok == 0 { GetLastError() } else { 0 };
        let mut current_session = 0;
        ProcessIdToSessionId(GetCurrentProcessId(), &mut current_session);
        (
            visible,
            iconic,
            session_ok,
            session_error,
            current_session,
            DwmGetWindowAttribute(hwnd, 14, &mut cloaked as *mut _ as *mut c_void, 4),
        )
    };
    eprintln!("Fixture HWND={hwnd:p} PID={pid} session={session} session_ok={session_ok} session_error={session_error} current_session={current_session} visible={visible} iconic={iconic} cloaked={cloaked} DWM=0x{:08X}", dwm_hr as u32);
    let (width, height) = (window.width().unwrap(), window.height().unwrap());
    let (probe_tx, probe_rx) = mpsc::channel();
    let start = Instant::now();
    let result = capture_item(
        ProbeWindow(window, probe_tx),
        "fixture".into(),
        width,
        height,
        None,
        CursorCaptureSettings::WithoutCursor,
    );
    let hr = probe_rx
        .recv_timeout(Duration::from_secs(1))
        .expect("conversion was not reached");
    eprintln!("CreateForWindow HRESULT=0x{:08X}", hr as u32);
    assert_eq!(hr, 0, "Windows rejected the synthetic fixture capture");
    assert!(
        visible != 0
            && iconic == 0
            && session_ok != 0
            && session == current_session
            && dwm_hr == 0
            && cloaked == 0,
        "fixture is not eligible for capture"
    );
    let (png, _) = result.unwrap().unwrap();
    assert!(png.len() >= 24 && &png[..8] == b"\x89PNG\r\n\x1a\n");
    let encoded_width = u32::from_be_bytes(png[16..20].try_into().unwrap());
    let encoded_height = u32::from_be_bytes(png[20..24].try_into().unwrap());
    eprintln!(
        "Fixture window {width}x{height}, PNG {encoded_width}x{encoded_height}, capture {:?}",
        start.elapsed()
    );
    // Decode only in memory. The fixture has a blue swatch and an orange swatch
    // in separate regions, plus black equation ink below each swatch.
    let decoder = png::Decoder::new(std::io::Cursor::new(&png));
    let mut reader = decoder.read_info().unwrap();
    let mut pixels = vec![0; reader.output_buffer_size().unwrap()];
    let info = reader.next_frame(&mut pixels).unwrap();
    assert_eq!(info.color_type, png::ColorType::Rgba);
    let sample = |x: u32, y: u32| {
        let px = x * info.width / 800;
        let py = y * info.height / 450;
        let index = ((py * info.width + px) * 4) as usize;
        &pixels[index..index + 4]
    };
    assert_eq!(&sample(70, 55)[..3], &[24, 96, 220]);
    assert_eq!(&sample(440, 55)[..3], &[232, 112, 24]);
    assert_eq!(&sample(250, 55)[..3], &[255, 255, 255]);
    let ink_in_region = |left: u32, right: u32| {
        (130..175)
            .flat_map(|y| (left..right).map(move |x| (x, y)))
            .filter(|&(x, y)| sample(x, y)[..3].iter().all(|&c| c < 80))
            .count()
    };
    let (first, second) = (ink_in_region(35, 270), ink_in_region(405, 680));
    assert!(
        first > 50 && second > 50,
        "equation ink missing: {first}, {second}"
    );
    eprintln!(
        "Verified synthetic swatches and separate equation regions: {first}, {second} ink samples"
    );

    // Exercise the production selection and crop code with the actual WGC
    // bytes over a pipe. No image is saved or included in process arguments.
    use std::io::Write;
    use std::process::{Command, Stdio};
    let python = std::env::var("HELPIE_FIXTURE_PYTHON").expect("set fixture Python with Pillow");
    let script = r#"
import sys, time
from io import BytesIO
from PIL import Image
from core.scribble import region_from_stroke, crop_frame
data = sys.stdin.buffer.read()
bounds = (0, 0, 800, 450)
points = [(390,115),(470,115),(550,115),(620,115),(700,115),
          (700,150),(700,190),(620,190),(550,190),(470,190),
          (390,190),(390,150),(390,115)]
start = time.perf_counter()
region = region_from_stroke(points, bounds)
assert region == (390,115,700,190), region
selection = dict(status='selected', bounds=bounds, region=region)
crop = crop_frame(data, selection, bounds)
assert crop is not None
elapsed = (time.perf_counter() - start) * 1000
with Image.open(BytesIO(data)) as source, Image.open(BytesIO(crop)) as result:
    expected = source.crop(region)
    assert result.size == (310,75) and result.tobytes() == expected.tobytes()
    rgb = result.convert('RGB')
    ink = sum(max(rgb.getpixel((x,y))) < 80 for y in range(75) for x in range(310))
    assert ink > 50, ink
assert crop_frame(data, selection, (0,0,801,450)) is None
print(f'Production right-equation selection/crop: 310x75, {ink} ink pixels, {elapsed:.2f} ms')
"#;
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap();
    let mut child = Command::new(python)
        .args(["-c", script])
        .current_dir(root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .unwrap();
    child.stdin.take().unwrap().write_all(&png).unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success(), "production crop check failed");
    eprint!("{}", String::from_utf8_lossy(&output.stdout));
}

type CaptureError = Box<dyn Error + Send + Sync>;
const LIVE_FRAME_MAX_WIDTH: u32 = 1600;
const LIVE_FRAME_MAX_PIXELS: u64 = 8 * 1024 * 1024;

fn valid_dimensions(width: i32, height: i32) -> bool {
    width > 0 && height > 0 && u64::from(width as u32) * u64::from(height as u32) <= MAX_PIXELS
}

pub struct LatestFrame {
    pub png: Vec<u8>,
    pub captured_at_ms: u128,
    pub target: String,
}

/// One request may own the gate, including while a timed-out WGC worker drains.
#[derive(Default)]
pub struct CaptureGate {
    state: Arc<Mutex<GateState>>,
}

#[derive(Default)]
struct GateState {
    active: bool,
    generation: u64,
    current: Option<Arc<AtomicBool>>,
}

pub struct CapturePermit {
    state: Arc<Mutex<GateState>>,
    cancelled: Arc<AtomicBool>,
}

impl CaptureGate {
    pub fn open(&self) {
        if let Ok(mut state) = self.state.lock() {
            if !state.active {
                state.generation = state.generation.wrapping_add(1);
                state.active = true;
            }
        }
    }

    pub fn close(&self) {
        if let Ok(mut state) = self.state.lock() {
            state.active = false;
            Self::invalidate(&mut state);
        }
    }

    fn invalidate(state: &mut GateState) {
        state.generation = state.generation.wrapping_add(1);
        if let Some(cancelled) = state.current.as_ref() {
            cancelled.store(true, Ordering::Release);
        }
    }

    pub fn generation(&self) -> u64 {
        self.state.lock().map(|state| state.generation).unwrap_or(0)
    }

    pub fn begin(&self, generation: u64) -> Option<Arc<CapturePermit>> {
        let mut state = self.state.lock().ok()?;
        if !state.active || state.generation != generation || state.current.is_some() {
            return None;
        }
        let cancelled = Arc::new(AtomicBool::new(false));
        state.current = Some(cancelled.clone());
        Some(Arc::new(CapturePermit {
            state: self.state.clone(),
            cancelled,
        }))
    }

    pub fn cancel(&self) {
        if let Ok(mut state) = self.state.lock() {
            Self::invalidate(&mut state);
        }
    }

    pub fn cancel_generation(&self, generation: u64) {
        if let Ok(mut state) = self.state.lock() {
            if state.generation == generation {
                Self::invalidate(&mut state);
            }
        }
    }
}

impl CapturePermit {
    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::Acquire)
    }

    /// WGC startup and stop can block inside the Windows library. Keep the
    /// permit in the worker until both have returned, even after a timeout.
    pub fn run_bounded<T, F>(
        self: &Arc<Self>,
        timeout: Duration,
        work: F,
    ) -> Result<T, CaptureError>
    where
        T: Send + 'static,
        F: FnOnce(Arc<AtomicBool>) -> Result<T, CaptureError> + Send + 'static,
    {
        let deadline = Instant::now() + timeout;
        let (sender, receiver) = mpsc::sync_channel(1);
        let worker_permit = self.clone();
        std::thread::Builder::new()
            .name("helpie-primary-capture".into())
            .spawn(move || {
                let result = if worker_permit.is_cancelled() {
                    Err("capture cancelled".into())
                } else {
                    work(worker_permit.cancelled.clone())
                };
                let _ = sender.send(result);
                // The worker owns the permit until WGC has fully stopped.
                drop(worker_permit);
            })?;
        loop {
            if self.is_cancelled() {
                return Err("capture cancelled".into());
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                self.cancelled.store(true, Ordering::Release);
                return Err("screen capture timed out".into());
            }
            match receiver.recv_timeout(remaining.min(Duration::from_millis(50))) {
                Ok(result) if !self.is_cancelled() => return result,
                Ok(_) => return Err("capture cancelled".into()),
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => {
                    return Err("capture worker failed".into())
                }
            }
        }
    }
}

pub fn capture_primary(cancelled: Arc<AtomicBool>) -> Result<Option<LatestFrame>, CaptureError> {
    if cancelled.load(Ordering::Acquire) {
        return Ok(None);
    }
    let monitor = Monitor::primary().map_err(|_| "primary display unavailable")?;
    let width = monitor.width().map_err(|_| "primary display unavailable")?;
    let height = monitor
        .height()
        .map_err(|_| "primary display unavailable")?;
    let target = monitor.name().unwrap_or_else(|_| "Primary display".into());
    if cancelled.load(Ordering::Acquire) {
        return Ok(None);
    }
    let result = capture_item(
        monitor,
        target,
        width as i32,
        height as i32,
        Some(cancelled.clone()),
        CursorCaptureSettings::WithoutCursor,
    )?;
    if cancelled.load(Ordering::Acquire) {
        return Ok(None);
    }
    Ok(result.map(|(png, target)| LatestFrame {
        png,
        target,
        captured_at_ms: now_ms(),
    }))
}

impl Drop for CapturePermit {
    fn drop(&mut self) {
        if let Ok(mut state) = self.state.lock() {
            if state
                .current
                .as_ref()
                .is_some_and(|value| Arc::ptr_eq(value, &self.cancelled))
            {
                state.current = None;
            }
        }
    }
}
fn now_ms() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis()
}
fn scaled_dimensions(width: u32, height: u32) -> (u32, u32) {
    let pixels = u64::from(width) * u64::from(height);
    let scale_width = f64::from(LIVE_FRAME_MAX_WIDTH) / f64::from(width);
    let scale_pixels = (LIVE_FRAME_MAX_PIXELS as f64 / pixels as f64).sqrt();
    let scale = 1.0_f64.min(scale_width).min(scale_pixels);
    (
        (f64::from(width) * scale).round().max(1.0) as u32,
        (f64::from(height) * scale).round().max(1.0) as u32,
    )
}

fn encode_downscaled_png(frame: &mut Frame<'_>) -> Result<Vec<u8>, CaptureError> {
    let width = frame.width();
    let height = frame.height();
    if width == 0 || height == 0 || u64::from(width) * u64::from(height) > MAX_PIXELS {
        return Err("capture dimensions exceed the limit".into());
    }
    let buffer = frame.buffer()?;
    let mut aligned = Vec::new();
    let pixels = buffer.as_nopadding_buffer(&mut aligned);
    let (out_width, out_height) = scaled_dimensions(width, height);
    let mut scaled = Vec::new();
    let output = if (out_width, out_height) == (width, height) {
        &pixels[..]
    } else {
        scaled.reserve(out_width as usize * out_height as usize * 4);
        for y in 0..out_height {
            let src_y = (u64::from(y) * u64::from(height) / u64::from(out_height)) as usize;
            for x in 0..out_width {
                let src_x = (u64::from(x) * u64::from(width) / u64::from(out_width)) as usize;
                let offset = (src_y * width as usize + src_x) * 4;
                scaled.extend_from_slice(&pixels[offset..offset + 4]);
            }
        }

        &scaled[..]
    };
    let mut encoded = Vec::new();
    {
        let mut encoder = png::Encoder::new(&mut encoded, out_width, out_height);
        encoder.set_color(png::ColorType::Rgba);
        encoder.set_depth(png::BitDepth::Eight);
        encoder.write_header()?.write_image_data(output)?;
    }
    Ok(encoded)
}

struct OneFrameCapture {
    sender: SyncSender<Result<Vec<u8>, String>>,
    cancelled: Option<Arc<AtomicBool>>,
}

struct OneFrameCaptureFlags {
    sender: SyncSender<Result<Vec<u8>, String>>,
    cancelled: Option<Arc<AtomicBool>>,
}

impl GraphicsCaptureApiHandler for OneFrameCapture {
    type Flags = OneFrameCaptureFlags;
    type Error = CaptureError;

    fn new(context: Context<Self::Flags>) -> Result<Self, Self::Error> {
        Ok(Self {
            sender: context.flags.sender,
            cancelled: context.flags.cancelled,
        })
    }

    fn on_frame_arrived(
        &mut self,
        frame: &mut Frame<'_>,
        control: InternalCaptureControl,
    ) -> Result<(), Self::Error> {
        if self
            .cancelled
            .as_ref()
            .is_some_and(|cancelled| cancelled.load(Ordering::Acquire))
        {
            control.stop();
            return Ok(());
        }
        let width = frame.width();
        let height = frame.height();
        if width == 0 || height == 0 || u64::from(width) * u64::from(height) > MAX_PIXELS {
            let _ = self
                .sender
                .send(Err("capture dimensions exceed the limit".into()));
            control.stop();
            return Ok(());
        }

        let encoded = encode_downscaled_png(frame)?;
        if encoded.len() > 40 * 1024 * 1024 {
            let _ = self
                .sender
                .send(Err("encoded capture exceeds the limit".into()));
            control.stop();
            return Ok(());
        }

        let _ = self.sender.send(Ok(encoded));
        control.stop();
        Ok(())
    }
}

/// Ask the Windows system picker for one display/window and return one PNG.
/// `Ok(None)` means the user cancelled or closed the picker.
pub fn capture_one_frame() -> Result<Option<(Vec<u8>, String)>, CaptureError> {
    let Some(picked) = GraphicsCapturePicker::pick_item()? else {
        return Ok(None);
    };
    let target_name = picked.item.DisplayName()?.to_string();
    let (width, height) = picked.size()?;
    if !valid_dimensions(width, height) {
        return Err("selected capture target exceeds the size limit".into());
    }
    // The picker owns a thread-affine HWND guard and must remain on this thread.
    let (sender, receiver) = mpsc::sync_channel(1);
    let settings = Settings::new(
        picked,
        CursorCaptureSettings::Default,
        DrawBorderSettings::Default,
        SecondaryWindowSettings::Default,
        MinimumUpdateIntervalSettings::Default,
        DirtyRegionSettings::Default,
        ColorFormat::Rgba8,
        OneFrameCaptureFlags {
            sender,
            cancelled: None,
        },
    );
    OneFrameCapture::start(settings)?;
    match receiver.recv() {
        Ok(Ok(image)) => Ok(Some((image, target_name))),
        Ok(Err(message)) => Err(message.into()),
        Err(_) => Err("Windows screen capture failed".into()),
    }
}

fn capture_item<T>(
    item: T,
    target_name: String,
    width: i32,
    height: i32,
    cancelled: Option<Arc<AtomicBool>>,
    cursor: CursorCaptureSettings,
) -> Result<Option<(Vec<u8>, String)>, CaptureError>
where
    T: TryInto<windows_capture::settings::GraphicsCaptureItemType> + Send + 'static,
{
    if !valid_dimensions(width, height) {
        return Err("selected capture target exceeds the size limit".into());
    }

    let (sender, receiver) = mpsc::sync_channel(1);
    let settings = Settings::new(
        item,
        cursor,
        DrawBorderSettings::Default,
        SecondaryWindowSettings::Default,
        MinimumUpdateIntervalSettings::Default,
        DirtyRegionSettings::Default,
        ColorFormat::Rgba8,
        OneFrameCaptureFlags {
            sender,
            cancelled: cancelled.clone(),
        },
    );
    if cancelled
        .as_ref()
        .is_some_and(|flag| flag.load(Ordering::Acquire))
    {
        return Ok(None);
    }
    let control = OneFrameCapture::start_free_threaded(settings)?;
    let deadline = Instant::now() + Duration::from_secs(4);
    let result = loop {
        if cancelled
            .as_ref()
            .is_some_and(|flag| flag.load(Ordering::Acquire))
        {
            break Ok(None);
        }
        if Instant::now() >= deadline {
            break Err("screen capture timed out".into());
        }
        match receiver.recv_timeout(Duration::from_millis(50)) {
            Ok(Ok(image)) => break Ok(Some((image, target_name))),
            Ok(Err(message)) => break Err(message.into()),
            Err(mpsc::RecvTimeoutError::Timeout) if !control.is_finished() => continue,
            Err(_) => break Err("Windows screen capture failed".into()),
        }
    };
    let _ = control.stop();
    if cancelled
        .as_ref()
        .is_some_and(|flag| flag.load(Ordering::Acquire))
    {
        return Ok(None);
    }
    result
}
