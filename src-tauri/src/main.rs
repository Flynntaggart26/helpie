#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! Helpie desktop shell.
//!
//! Owns the window, spawns the Python backend as a sidecar (`helpie-core.exe`),
//! waits for its HTTP server, then loads the UI. The backend asks for windows
//! through a tiny localhost control endpoint started here.

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{
    AppHandle, Manager, PhysicalPosition, PhysicalSize, Url, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder, WindowEvent,
};

#[cfg(windows)]
mod capture;

/// Set by `--hidden` (autostart): start the backend without popping the window.
static START_HIDDEN: AtomicBool = AtomicBool::new(false);
/// Set once the user explicitly asked for the window (Ctrl+H), so the late
/// "stay hidden" enforcement stops fighting them.
static USER_SHOWED: AtomicBool = AtomicBool::new(false);
/// True only while the Ctrl+H desktop companion is visible. The capture API
/// refuses to start a live frame session while this flag is false.
static COMPANION_ACTIVE: AtomicBool = AtomicBool::new(false);
static COMPANION_LIFECYCLE: Mutex<()> = Mutex::new(());
static DESK_PANEL_OPERATIONS: Mutex<()> = Mutex::new(());
static PAPER_OPERATIONS: Mutex<()> = Mutex::new(());
static PAPER_CONTROL_TOKEN: OnceLock<String> = OnceLock::new();
static CHAT_EXPANDED: AtomicBool = AtomicBool::new(false);

const MAIN_W: f64 = 1180.0;
const MAIN_H: f64 = 780.0;
const TINY_W: f64 = 380.0;
const TINY_H: f64 = 220.0;
const MAX_CONTROL_HEADER: usize = 4096;

struct Backend {
    child: Mutex<Option<Child>>,
    port: Mutex<u16>,
}

/// Tracks every overlay window, one per monitor, so they can be shown and
/// hidden together. Window names are unique (`overlay-0`, `overlay-1`, …).
struct OverlayWindows {
    handles: Mutex<Vec<WebviewWindow>>,
}

// --------------------------------------------------------------------------- //
//  Paths and probing
// --------------------------------------------------------------------------- //
fn data_dir() -> PathBuf {
    // The Python backend honours HELPIE_DATA_DIR, so the shell must use the
    // same directory or the two disagree about where port.txt lives.
    if let Ok(override_dir) = std::env::var("HELPIE_DATA_DIR") {
        let trimmed = override_dir.trim();
        if !trimmed.is_empty() {
            return PathBuf::from(trimmed);
        }
    }
    match std::env::var("APPDATA") {
        Ok(base) => PathBuf::from(base).join("Helpie"),
        Err(_) => PathBuf::from("data"),
    }
}

/// Small append-only log so a failed start on someone else's machine is
/// diagnosable instead of a silent splash screen.
fn log(message: &str) {
    use std::io::Write as _;
    let _ = std::fs::create_dir_all(data_dir());
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(data_dir().join("shell.log"))
    {
        let _ = writeln!(file, "{message}");
    }
}

fn read_port_file() -> Option<u16> {
    std::fs::read_to_string(data_dir().join("port.txt"))
        .ok()
        .and_then(|raw| raw.trim().parse::<u16>().ok())
}

/// The health probe request. The Host header must carry the port: the backend
/// rejects any Host that is not exactly `127.0.0.1:<port>` with 421, so a
/// port-less Host makes the shell think its own backend never started.
fn health_request(port: u16) -> String {
    format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n")
}

/// True when something answers `/api/health` with a 200 on this port.
fn http_ok(port: u16) -> bool {
    let addr = match format!("127.0.0.1:{port}").parse() {
        Ok(addr) => addr,
        Err(_) => return false,
    };
    let mut stream = match TcpStream::connect_timeout(&addr, Duration::from_millis(600)) {
        Ok(stream) => stream,
        Err(_) => return false,
    };
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    if stream.write_all(health_request(port).as_bytes()).is_err() {
        return false;
    }
    let mut buf = [0u8; 256];
    match stream.read(&mut buf) {
        Ok(n) if n > 0 => String::from_utf8_lossy(&buf[..n]).contains("200"),
        _ => false,
    }
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|addr| addr.port())
        .unwrap_or(8765)
}

fn base_url(port: u16) -> String {
    format!("http://127.0.0.1:{port}")
}

// --------------------------------------------------------------------------- //
//  Backend sidecar
// --------------------------------------------------------------------------- //
fn sidecar_path() -> Option<PathBuf> {
    let exe_dir = std::env::current_exe().ok()?.parent()?.to_path_buf();

    // Installed layout puts the folder next to the shell; the dev layout keeps
    // it under src-tauri/sidecar. Try both so `cargo run` works too.
    let candidates = [
        exe_dir.join("helpie-core").join("helpie-core.exe"),
        exe_dir
            .join("sidecar")
            .join("helpie-core")
            .join("helpie-core.exe"),
        exe_dir.join("helpie-core.exe"),
        exe_dir
            .join("sidecar")
            .join("helpie-core")
            .join("helpie-core.exe"),
    ];
    candidates.into_iter().find(|path| path.exists())
}

/// Older installers shipped `helpie-core.exe` next to the shell; 1.16.1 ships a
/// folder. Remove the leftover so a stale 80 MB binary does not linger after an
/// upgrade (nothing probes it any more).
fn cleanup_legacy_sidecar() {
    let Ok(exe) = std::env::current_exe() else {
        return;
    };
    let Some(dir) = exe.parent() else {
        return;
    };
    let legacy = dir.join("helpie-core.exe");
    if dir.join("helpie-core").join("helpie-core.exe").exists()
        && legacy.exists()
        && std::fs::remove_file(&legacy).is_ok()
    {
        log("cleanup: removed legacy helpie-core.exe");
    }
}

fn spawn_backend(port: u16, control_port: u16, control_token: &str) -> Option<Child> {
    let exe = sidecar_path()?;
    let mut command = Command::new(&exe);
    command
        .env("HELPIE_PORT", port.to_string())
        .env("HELPIE_CONTROL_PORT", control_port.to_string())
        .env("HELPIE_CONTROL_TOKEN", control_token)
        .env("HELPIE_SHELL_PID", std::process::id().to_string())
        .env("HELPIE_NO_BROWSER", "1")
        .env("HELPIE_DATA_DIR", data_dir())
        .current_dir(exe.parent()?);

    // Keep an autostart launch silent: no greeting, no voice, no window.
    if START_HIDDEN.load(Ordering::Relaxed) {
        command.arg("--hidden");
    }

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        command.creation_flags(CREATE_NO_WINDOW);
    }

    match command.spawn() {
        Ok(child) => Some(child),
        Err(err) => {
            eprintln!("[helpie] could not start backend: {err}");
            None
        }
    }
}

// --------------------------------------------------------------------------- //
//  Windows
// --------------------------------------------------------------------------- //
fn show_main(app: &AppHandle, port: u16, force: bool) {
    show_main_at(app, port, force, false);
}

fn show_main_at(app: &AppHandle, port: u16, force: bool, settings: bool) {
    if !force && !START_HIDDEN.load(Ordering::Relaxed) {
        show_companion(app, port);
        return;
    }
    let base = base_url(port);
    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    let current = window.url().map(|url| url.to_string()).unwrap_or_default();
    if settings {
        // A splash or a still-loading page may not have installed its handler.
        // Preserve the request until boot completes without reloading a live view.
        let _ = window.eval(&format!(r#"if (location.origin === '{base}') {{ window.helpieSettingsPending = true; if (window.helpieOpenSettings) window.helpieOpenSettings(); }} else location.replace('{base}/?view=settings');"#));
    } else if !current.starts_with(&base) {
        // window.eval is used instead of a Rust navigation call so it also works
        // once the webview is showing a remote (localhost) page.
        let _ = window.eval(&format!("location.replace('{base}/');"));
    }
    if force || !START_HIDDEN.load(Ordering::Relaxed) {
        if force {
            USER_SHOWED.store(true, Ordering::Relaxed);
            hide_tiny(app);
            hide_overlay(app);
        }
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }

    // WebView2 shows the host window when the webview finishes attaching, which
    // undoes `visible(false)`. The backend can take a while to boot, so keep
    // pushing it back down until the page has settled.
    let hidden_window = window.clone();
    std::thread::spawn(move || {
        for _ in 0..150 {
            std::thread::sleep(Duration::from_millis(400));
            if USER_SHOWED.load(Ordering::Relaxed) {
                return;
            }
            if hidden_window.is_visible().unwrap_or(false) {
                let _ = hidden_window.hide();
            }
        }
    });
}

fn tiny_position(app: &AppHandle) -> PhysicalPosition<i32> {
    let monitor = app
        .primary_monitor()
        .ok()
        .flatten()
        .or_else(|| app.available_monitors().ok()?.into_iter().next());
    let Some(monitor) = monitor else {
        return PhysicalPosition::new(16, 16);
    };
    let origin = monitor.position();
    let size = monitor.size();
    let scale = monitor.scale_factor();
    let width = (TINY_W * scale).round() as i32;
    let height = (TINY_H * scale).round() as i32;
    let margin = (16.0 * scale).round() as i32;
    PhysicalPosition::new(
        origin.x + (size.width as i32 - width - margin).max(0),
        origin.y + (size.height as i32 - height - margin).max(0),
    )
}

fn show_tiny(app: &AppHandle, port: u16) {
    let base = base_url(port);
    let url = format!("{base}/?view=tiny");

    if let Some(window) = app.get_webview_window("tiny") {
        let _ = window.eval(&format!("location.replace('{url}');"));
        let _ = window.set_position(tiny_position(app));
        let _ = window.show();
        let _ = window.set_focus();
        return;
    }

    let parsed = match Url::parse(&url) {
        Ok(parsed) => parsed,
        Err(_) => return,
    };
    let built = WebviewWindowBuilder::new(app, "tiny", WebviewUrl::External(parsed))
        .title("Helpie")
        .inner_size(TINY_W, TINY_H)
        .resizable(false)
        .maximizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .content_protected(true)
        .focused(true)
        .visible(false)
        .build();

    match built {
        Ok(window) => {
            let _ = window.set_position(tiny_position(app));
            let _ = window.show();
            let _ = window.set_focus();
        }
        Err(err) => eprintln!("[helpie] could not open tiny window: {err}"),
    }
}

fn hide_tiny(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("tiny") {
        let _ = window.hide();
    }
    hide_overlay(app);
}

// --------------------------------------------------------------------------- //
//  Screen overlay
// --------------------------------------------------------------------------- //
// The overlay is the Phase 1 annotation layer: a transparent, click-through
// window that covers the primary monitor and never takes focus. It draws a
// marker that is deliberately distinct from the user's pointer. It is a visual
// surface only - it cannot click, type, or capture screen pixels. The delayed
// pointer echo is sampled locally by the backend while this window is visible.
fn show_overlay(app: &AppHandle, port: u16) {
    let url = format!("{}/?view=overlay", base_url(port));

    // Existing overlay windows already have their monitor bounds in the URL.
    {
        let state = app.state::<OverlayWindows>();
        let handles = state.handles.lock().unwrap();
        if !handles.is_empty() {
            for window in handles.iter() {
                let _ = window.eval("window.helpieResumeOverlay?.();");
                show_without_activation(window);
            }
            return;
        }
    }

    // Create one overlay window per monitor so the annotation layer covers
    // every display, including mixed-DPI setups. Physical coordinates place
    // each window exactly on its monitor regardless of scale factor.
    let mut new_handles = Vec::new();
    let primary_monitor = app.primary_monitor().ok().flatten();
    match app.available_monitors() {
        Ok(monitors) => {
            for (index, monitor) in monitors.iter().enumerate() {
                let window_name = format!("overlay-{}", index);
                let position = monitor.position();
                let size = monitor.size();
                let is_primary = primary_monitor.as_ref().map_or(index == 0, |primary| {
                    primary.position() == position && primary.size() == size
                });
                let mut monitor_url = match Url::parse(&url) {
                    Ok(p) => p,
                    Err(_) => continue,
                };
                monitor_url
                    .query_pairs_mut()
                    .append_pair("screen_x", &position.x.to_string())
                    .append_pair("screen_y", &position.y.to_string())
                    .append_pair("screen_w", &size.width.to_string())
                    .append_pair("screen_h", &size.height.to_string())
                    .append_pair("screen_primary", if is_primary { "1" } else { "0" });
                let parsed = monitor_url;
                let built =
                    WebviewWindowBuilder::new(app, &window_name, WebviewUrl::External(parsed))
                        .title("Helpie overlay")
                        .decorations(false)
                        .transparent(true)
                        .shadow(false)
                        .resizable(false)
                        .maximizable(false)
                        .minimizable(false)
                        .always_on_top(true)
                        .skip_taskbar(true)
                        .content_protected(true)
                        .focused(false)
                        .visible(false)
                        .build();

                if let Ok(window) = built {
                    // Click-through: the overlay must never sit between the
                    // user and their work.
                    let _ = window.set_ignore_cursor_events(true);
                    let _ = window.set_position(PhysicalPosition::new(position.x, position.y));
                    let _ = window.set_size(PhysicalSize::new(size.width, size.height));
                    show_without_activation(&window);
                    new_handles.push(window);
                }
            }
        }
        Err(err) => eprintln!("[helpie] could not enumerate monitors: {err}"),
    }

    if !new_handles.is_empty() {
        let state = app.state::<OverlayWindows>();
        let mut handles = state.handles.lock().unwrap();
        *handles = new_handles;
    }
}

fn hide_overlay(app: &AppHandle) {
    let _guard = DESK_PANEL_OPERATIONS.lock().unwrap_or_else(|e| e.into_inner());
    {
        let _lifecycle = COMPANION_LIFECYCLE.lock().unwrap_or_else(|e| e.into_inner());
        COMPANION_ACTIVE.store(false, Ordering::Release);
        #[cfg(windows)]
        if let Some(gate) = app.try_state::<capture::CaptureGate>() {
            gate.close();
        }
    }
    for label in ["desk-chat", "desk-notes"] {
        if let Some(window) = app.get_webview_window(label) {
            hide_without_activation(&window);
        }
    }
    if let Some(window) = app.get_webview_window("voice-close") {
        hide_without_activation(&window);
    }
    let state = app.state::<OverlayWindows>();
    let handles = state.handles.lock().unwrap();
    for window in handles.iter() {
        let _ =
            window.eval("window.helpieClearAnnotations?.(); window.helpieOverlayActive = false;");
        hide_without_activation(window);
    }
}

fn chat_can_expand(visible: bool, companion_active: bool) -> bool {
    visible && companion_active
}

fn show_companion(app: &AppHandle, port: u16) {
    {
        let _lifecycle = COMPANION_LIFECYCLE.lock().unwrap_or_else(|e| e.into_inner());
        #[cfg(windows)]
        if let Some(gate) = app.try_state::<capture::CaptureGate>() {
            gate.open();
        }
        COMPANION_ACTIVE.store(true, Ordering::Release);
    }
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.hide();
    }
    if let Some(tiny) = app.get_webview_window("tiny") {
        let _ = tiny.hide();
    }
    show_overlay(app, port);
    show_voice_close(app, port);
}

fn desktop_action_rect_in_work_area(rect: [i32; 4], work: [i32; 4]) -> bool {
    rect[0] < rect[2] && rect[1] < rect[3] && work[0] < work[2] && work[1] < work[3]
        && rect[0] >= work[0] && rect[1] >= work[1]
        && rect[2] <= work[2] && rect[3] <= work[3]
}

#[cfg(windows)]
fn desktop_action_work_area() -> Option<[i32; 4]> {
    use std::ffi::c_void;
    #[link(name = "user32")]
    extern "system" {
        fn SystemParametersInfoW(action: u32, param: u32, value: *mut c_void, flags: u32) -> i32;
    }
    const SPI_GETWORKAREA: u32 = 0x0030;
    let mut rect = [0i32; 4];
    let ok = unsafe { SystemParametersInfoW(SPI_GETWORKAREA, 0, rect.as_mut_ptr().cast(), 0) };
    (ok != 0).then_some(rect)
}

#[cfg(windows)]
fn desktop_action_window_rect(window: &WebviewWindow) -> Option<[i32; 4]> {
    use std::ffi::c_void;
    #[link(name = "user32")]
    extern "system" {
        fn IsWindowVisible(hwnd: *mut c_void) -> i32;
        fn GetWindowRect(hwnd: *mut c_void, rect: *mut i32) -> i32;
    }
    let hwnd = window.hwnd().ok()?.0 as *mut c_void;
    let mut rect = [0i32; 4];
    let ok = unsafe { IsWindowVisible(hwnd) != 0 && GetWindowRect(hwnd, rect.as_mut_ptr()) != 0 };
    ok.then_some(rect)
}

// A small stop control shown without taking focus from the reviewed window.
fn show_desktop_action(app: &AppHandle, port: u16) -> bool {
    #[cfg(not(windows))]
    return false;
    #[cfg(windows)]
    let Some(work) = desktop_action_work_area() else { return false };
    let Some(monitor) = app.primary_monitor().ok().flatten() else { return false };
    let window = if let Some(existing) = app.get_webview_window("desktop-action") {
        existing
    } else {
        let Ok(url) = Url::parse(&format!("{}/?view=desktop-action", base_url(port))) else { return false };
        let Ok(window) = WebviewWindowBuilder::new(app, "desktop-action", WebviewUrl::External(url))
            .title("Helpie desktop action")
            .decorations(false).inner_size(250.0, 54.0).resizable(false)
            .always_on_top(true).skip_taskbar(true).content_protected(true)
            .focused(false).visible(false).build() else { return false };
        window
    };
    let scale = monitor.scale_factor();
    let width = (250.0 * scale).round() as u32;
    let height = (54.0 * scale).round() as u32;
    let margin = (16.0 * scale).round() as i32;
    #[cfg(windows)]
    {
        let Some(x) = work[2].checked_sub(width as i32).and_then(|v| v.checked_sub(margin)) else { return false };
        let Some(y) = work[3].checked_sub(height as i32).and_then(|v| v.checked_sub(margin)) else { return false };
        if x < work[0] || y < work[1]
            || window.set_size(PhysicalSize::new(width, height)).is_err()
            || window.set_position(PhysicalPosition::new(x, y)).is_err()
        {
            hide_without_activation(&window);
            return false;
        }
        show_interactive_without_activation(&window);
        let mut valid = false;
        for _ in 0..20 {
            valid = desktop_action_window_rect(&window).is_some_and(|rect| {
                desktop_action_work_area() == Some(work)
                    && desktop_action_rect_in_work_area(rect, work)
                    && rect[0].abs_diff(x) <= 4 && rect[1].abs_diff(y) <= 4
                    && i64::from(rect[2]) - i64::from(rect[0]) >= i64::from(width)
                    && i64::from(rect[3]) - i64::from(rect[1]) >= i64::from(height)
            });
            if valid { break; }
            std::thread::sleep(std::time::Duration::from_millis(25));
        }
        if !valid {
            hide_without_activation(&window);
            return false;
        }
    }
    if window.eval("window.helpieDesktopIndicatorReady?.()").is_err() {
        hide_without_activation(&window);
        return false;
    }
    true
}

fn show_desk_panel(app: &AppHandle, port: u16, label: &str) -> bool {
    let Some(monitor) = app.primary_monitor().ok().flatten() else { return false };
    let chat = label == "desk-chat";
    if chat && !COMPANION_ACTIVE.load(Ordering::Relaxed) {
        show_companion(app, port);
    }
    let view = if chat { "chat" } else { "notes" };
    let window = if let Some(existing) = app.get_webview_window(label) {
        existing
    } else {
        let Ok(url) = Url::parse(&format!("{}/?view={view}&panel=1", base_url(port))) else { return false };
        let Ok(window) = WebviewWindowBuilder::new(app, label, WebviewUrl::External(url))
            .title(if chat { "Helpie Chat" } else { "Helpie Notebook" })
            .decorations(!chat).inner_size(560.0, 460.0).always_on_top(true).skip_taskbar(true).content_protected(true)
            .focused(false).visible(false).build() else { return false };
        window
    };
    let scale = monitor.scale_factor();
    let gap = (72.0 * scale) as i32;
    let width = ((if chat { 440.0 } else { 560.0 }) * scale).min(monitor.size().width as f64) as u32;
    let height = ((if chat { if CHAT_EXPANDED.load(Ordering::Relaxed) { 360.0 } else { 94.0 } } else { 460.0 }) * scale).min((monitor.size().height as i32 - gap - 48).max(1) as f64) as u32;
    if window.set_size(PhysicalSize::new(width, height)).is_err() || window.set_position(PhysicalPosition::new(
        monitor.position().x + (monitor.size().width - width) as i32 / 2,
        monitor.position().y + gap,
    )).is_err() { return false; }
    if chat {
        if window.show().is_err() { return false; }
        let _ = window.set_focus();
        let _ = window.eval("window.helpieChatReopened?.(); document.getElementById('input')?.focus()");
    } else {
        show_interactive_without_activation(&window);
        if !window.is_visible().unwrap_or(false) { return false; }
    }
    true
}

fn paper_card_label(action: &str, prefix: &str) -> Option<String> {
    let id = action.strip_prefix(prefix)?;
    if id.len() != 32 || !id.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
        return None;
    }
    Some(format!("paper-{id}"))
}

fn notify_paper_closed(port: u16, label: &str) {
    let Some(id) = label.strip_prefix("paper-") else { return };
    if paper_card_label(&format!("card-close-{id}"), "card-close-").is_none() { return; }
    let Some(token) = PAPER_CONTROL_TOKEN.get() else { return };
    let Ok(mut stream) = TcpStream::connect_timeout(&([127, 0, 0, 1], port).into(), Duration::from_secs(2)) else { return };
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let request = format!("POST /api/note-cards/native-closed/{id} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Helpie-Control-Token: {token}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
    let _ = stream.write_all(request.as_bytes());
}

// Native decorations supply the Windows drag, resize, keyboard and close behavior.
// Show without activation, then allow normal interaction when the user clicks.
fn show_paper_card(app: &AppHandle, port: u16, action: &str) -> bool {
    let Some(label) = paper_card_label(action, "card-open-") else { return false };
    if app.get_webview_window(&label).is_some() { return true; }
    let count = app.webview_windows().keys().filter(|key| key.starts_with("paper-")).count();
    if count >= 8 { return false; }
    let Some(monitor) = app.primary_monitor().ok().flatten() else { return false };
    let id = &label[6..];
    let Ok(url) = Url::parse(&format!("{}/?view=note-card&id={id}", base_url(port))) else { return false };
    let scale = monitor.scale_factor();
    let screen = monitor.size();
    let width = (480.0 * scale).round() as u32;
    let height = (440.0 * scale).round() as u32;
    let width = width.min(screen.width.saturating_sub((24.0 * scale) as u32));
    let height = height.min(screen.height.saturating_sub((80.0 * scale) as u32));
    if width < 200 || height < 140 { return false; }
    let Ok(window) = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url))
        .title("Helpie Paper").decorations(true).resizable(true)
        .always_on_top(true).skip_taskbar(true).content_protected(true)
        .inner_size(width as f64 / scale, height as f64 / scale)
        .focused(false).visible(false).build() else { return false };
    let offset = (count as f64 * 26.0 * scale).round() as u32;
    let margin = (16.0 * scale).round() as u32;
    let x = screen.width.saturating_sub(width.saturating_add(margin).saturating_add(offset));
    let y = margin.saturating_add(offset).min(screen.height.saturating_sub(height));
    let pos = monitor.position();
    if window.set_position(PhysicalPosition::new(pos.x + x as i32, pos.y + y as i32)).is_err() {
        let _ = window.destroy();
        return false;
    }
    #[cfg(windows)]
    {
        use std::ffi::c_void;
        #[link(name = "user32")]
        extern "system" { fn ShowWindow(hwnd: *mut c_void, cmd: i32) -> i32; }
        let Ok(hwnd) = window.hwnd() else { let _ = window.destroy(); return false };
        unsafe { ShowWindow(hwnd.0 as *mut c_void, 4); } // SW_SHOWNOACTIVATE
    }
    #[cfg(not(windows))]
    if window.show().is_err() { let _ = window.destroy(); return false; }
    true
}

// A small interactive window leaves the full-screen annotation layer click-through.
fn show_voice_close(app: &AppHandle, port: u16) {
    let Some(monitor) = app.primary_monitor().ok().flatten() else { return };
    let window = if let Some(window) = app.get_webview_window("voice-close") {
        let _ = window.eval("(() => { const b = document.querySelector('.voice-close-button'); if (b) b.disabled = false; })();");
        window
    } else {
        let Ok(url) = Url::parse(&format!("{}/?view=voice-close", base_url(port))) else { return };
        let Ok(window) = WebviewWindowBuilder::new(app, "voice-close", WebviewUrl::External(url))
            .title("Close Helpie companion")
            .decorations(false).transparent(true).shadow(false).resizable(false)
            .always_on_top(true).skip_taskbar(true).content_protected(true)
            .focused(false).visible(false).build()
            else { return };
        window
    };
    let scale = monitor.scale_factor();
    let size = (36.0 * scale).round() as u32;
    let position = monitor.position();
    let toolbar_width = (392.0 * scale).round() as u32;
    let x = position.x + ((monitor.size().width as i32 / 2) + (130.0 * scale).round() as i32)
        .min(monitor.size().width.saturating_sub(toolbar_width) as i32);
    let y = position.y + (24.0 * scale).round() as i32;
    let _ = window.set_position(PhysicalPosition::new(x, y));
    let _ = window.set_size(PhysicalSize::new(toolbar_width, size));
    show_interactive_without_activation(&window);
}

/// Hide through Win32 rather than `window.hide()`.
///
/// The overlay is shown with a raw `ShowWindow`, so tao's tracked window flags
/// still say "hidden". `hide()` only applies a *diff* against those flags, so it
/// does nothing and the overlay stays on screen.
#[cfg(windows)]
fn hide_without_activation(window: &WebviewWindow) {
    use std::ffi::c_void;

    #[link(name = "user32")]
    extern "system" {
        fn ShowWindow(hwnd: *mut c_void, cmd: i32) -> i32;
    }

    const SW_HIDE: i32 = 0;

    if let Ok(hwnd) = window.hwnd() {
        unsafe {
            ShowWindow(hwnd.0 as *mut c_void, SW_HIDE);
        }
    }
}

#[cfg(not(windows))]
fn hide_without_activation(window: &WebviewWindow) {
    let _ = window.hide();
}

/// Show a window without activating it, so the overlay never steals focus from
/// whatever the user is doing.
#[cfg(windows)]
fn show_without_activation(window: &WebviewWindow) {
    show_window_without_activation(window, true);
}

#[cfg(windows)]
fn show_interactive_without_activation(window: &WebviewWindow) {
    show_window_without_activation(window, false);
}

#[cfg(windows)]
fn show_window_without_activation(window: &WebviewWindow, click_through: bool) {
    use std::ffi::c_void;

    #[link(name = "user32")]
    extern "system" {
        fn ShowWindow(hwnd: *mut c_void, cmd: i32) -> i32;
        fn GetWindowLongPtrW(hwnd: *mut c_void, index: i32) -> isize;
        fn SetWindowLongPtrW(hwnd: *mut c_void, index: i32, value: isize) -> isize;
    }

    const GWL_EXSTYLE: i32 = -20;
    const WS_EX_TRANSPARENT: isize = 0x0000_0020;
    const WS_EX_TOOLWINDOW: isize = 0x0000_0080;
    const WS_EX_NOACTIVATE: isize = 0x0800_0000;
    const SW_SHOWNOACTIVATE: i32 = 4;

    let Ok(hwnd) = window.hwnd() else {
        return;
    };
    let raw = hwnd.0 as *mut c_void;
    unsafe {
        let style = GetWindowLongPtrW(raw, GWL_EXSTYLE);
        SetWindowLongPtrW(
            raw,
            GWL_EXSTYLE,
            (if click_through { style | WS_EX_TRANSPARENT } else { style & !WS_EX_TRANSPARENT })
                | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        );
        ShowWindow(raw, SW_SHOWNOACTIVATE);
    }
}

#[cfg(not(windows))]
fn show_without_activation(window: &WebviewWindow) {
    let _ = window.show();
}

#[cfg(not(windows))]
fn show_interactive_without_activation(window: &WebviewWindow) {
    let _ = window.show();
}

// --------------------------------------------------------------------------- //
//  Tray
// --------------------------------------------------------------------------- //
fn current_port(app: &AppHandle) -> Option<u16> {
    let state = app.try_state::<Backend>()?;
    let port = *state.port.lock().ok()?;
    if port == 0 {
        read_port_file()
    } else {
        Some(port)
    }
}

fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Show Helpie", true, None::<&str>)?;
    let tiny = MenuItem::with_id(app, "tiny", "Show companion", true, None::<&str>)?;
    let overlay = MenuItem::with_id(app, "overlay", "Show screen overlay", true, None::<&str>)?;
    let hide = MenuItem::with_id(
        app,
        "hide-overlay",
        "Hide screen overlay",
        true,
        None::<&str>,
    )?;
    let separator = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Helpie", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&show, &tiny, &overlay, &hide, &separator, &quit])?;

    let mut builder = TrayIconBuilder::with_id("helpie-tray")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .tooltip("Helpie");
    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }

    builder
        .on_menu_event(|app, event| match event.id().as_ref() {
            "show" => {
                if let Some(port) = current_port(app) {
                    show_main(app, port, true);
                }
            }
            "tiny" => {
                if let Some(port) = current_port(app) {
                    show_companion(app, port);
                }
            }
            "overlay" => {
                if let Some(port) = current_port(app) {
                    show_overlay(app, port);
                }
            }
            "hide-overlay" => hide_overlay(app),
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;

    Ok(())
}

// --------------------------------------------------------------------------- //
//  Control endpoint used by the Python backend
// --------------------------------------------------------------------------- //
fn new_control_token() -> Option<String> {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).ok()?;
    Some(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

fn start_control(app: AppHandle, backend_port: u16, token: String) -> std::io::Result<u16> {
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let port = listener.local_addr()?.port();

    std::thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let app = app.clone();
            let token = token.clone();
            std::thread::spawn(move || handle_control(&app, backend_port, &token, stream));
        }
    });

    Ok(port)
}

fn read_control_headers(stream: &mut TcpStream) -> Result<Vec<u8>, u16> {
    stream
        .set_read_timeout(Some(Duration::from_secs(2)))
        .map_err(|_| 400u16)?;
    let mut request_bytes = Vec::with_capacity(512);
    let mut chunk = [0u8; 512];
    loop {
        let read = match stream.read(&mut chunk) {
            Ok(0) => return Err(400),
            Ok(read) => read,
            Err(_) => return Err(400),
        };
        request_bytes.extend_from_slice(&chunk[..read]);
        if request_bytes.len() > MAX_CONTROL_HEADER {
            return Err(431);
        }
        if request_bytes.windows(4).any(|window| window == b"\r\n\r\n") {
            return Ok(request_bytes);
        }
    }
}

fn write_control_error(stream: &mut TcpStream, status: u16) {
    let response: &[u8] = match status {
        431 => b"HTTP/1.1 431 Request Header Fields Too Large\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        _ => b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
    };
    let _ = stream.write_all(response);
}

fn handle_control(app: &AppHandle, port: u16, token: &str, mut stream: TcpStream) {
    let request_bytes = match read_control_headers(&mut stream) {
        Ok(bytes) => bytes,
        Err(status) => {
            write_control_error(&mut stream, status);
            return;
        }
    };

    let request = String::from_utf8_lossy(&request_bytes).to_string();
    let mut lines = request.split("\r\n");
    let mut request_line = lines.next().unwrap_or("").split_whitespace();
    let method = request_line.next().unwrap_or("");
    let target = request_line.next().unwrap_or("");
    let version = request_line.next().unwrap_or("");
    if !matches!(method, "GET" | "POST")
        || !matches!(version, "HTTP/1.0" | "HTTP/1.1")
        || request_line.next().is_some()
    {
        let _ = stream.write_all(
            b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
        return;
    }

    let mut supplied_token = None;
    let mut supplied_generation = None;
    let mut duplicate_token = false;
    for line in lines {
        if line.is_empty() {
            break;
        }
        if let Some((name, value)) = line.split_once(':') {
            if name.eq_ignore_ascii_case("x-helpie-capture-generation") {
                if supplied_generation.is_some() || value.trim().parse::<u64>().is_err() {
                    write_control_error(&mut stream, 400);
                    return;
                }
                supplied_generation = value.trim().parse::<u64>().ok();
            }
            if name.eq_ignore_ascii_case("x-helpie-control-token") {
                if supplied_token.is_some() {
                    duplicate_token = true;
                    break;
                }
                supplied_token = Some(value.trim());
            }
        }
    }
    if duplicate_token || !supplied_token.is_some_and(|value| token_matches(value, token)) {
        let _ = stream
            .write_all(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }

    let action = target
        .strip_prefix('/')
        .unwrap_or("")
        .split('?')
        .next()
        .unwrap_or("")
        .to_string();
    if paper_card_label(&action, "card-open-").is_some()
        || paper_card_label(&action, "card-close-").is_some()
    {
        if method != "GET" || target != format!("/{action}") {
            write_control_error(&mut stream, 405);
            return;
        }
        let _guard = PAPER_OPERATIONS.lock().unwrap_or_else(|e| e.into_inner());
        let success = if action.starts_with("card-open-") {
            show_paper_card(app, port, &action)
        } else {
            paper_card_label(&action, "card-close-")
                .and_then(|label| app.get_webview_window(&label))
                .is_some_and(|window| window.close().is_ok())
        };
        if !success { write_control_error(&mut stream, 503); return; }
        let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok");
        return;
    }
    if action == "capture" {
        if method != "POST" || target != "/capture" {
            let _ = stream.write_all(
                b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
            );
            return;
        }
        #[cfg(windows)]
        match capture::capture_one_frame() {
            Ok(Some((image, target_name))) => {
                let safe_target: String = target_name
                    .chars()
                    .filter(|character| character.is_ascii_graphic() || *character == ' ')
                    .take(200)
                    .collect();
                let header = format!(
                    "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: {}\r\nX-Helpie-Capture-Target: {}\r\nConnection: close\r\n\r\n",
                    image.len(), safe_target
                );
                if stream.write_all(header.as_bytes()).is_ok() {
                    let _ = stream.write_all(&image);
                }
            }
            Ok(None) => {
                let _ = stream.write_all(
                    b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                );
            }
            Err(_) => {
                let _ = stream.write_all(
                    b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
                );
            }
        }
        #[cfg(not(windows))]
        let _ = stream.write_all(
            b"HTTP/1.1 501 Not Implemented\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
        return;
    }
    if action == "capture-primary-once" {
        if method != "POST" || target != "/capture-primary-once" || supplied_generation.is_none() {
            let _ = stream.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        if !COMPANION_ACTIVE.load(Ordering::Acquire) {
            let _ = stream.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        #[cfg(windows)]
        {
            let gate = app.state::<capture::CaptureGate>();
            let deadline = Instant::now() + Duration::from_secs(7);
            let Some(permit) = gate.begin(supplied_generation.unwrap()) else {
                let _ = stream.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                return;
            };
            let result = permit.run_bounded(Duration::from_secs(5), capture::capture_primary);
            if permit.is_cancelled() || !COMPANION_ACTIVE.load(Ordering::Acquire) {
                let _ = stream.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                return;
            }
            match result {
                Ok(Some(frame)) => {
                    let safe_target: String = frame.target.chars()
                        .filter(|c| c.is_ascii_alphanumeric() || *c == ' ' || *c == '-')
                        .take(100).collect();
                    let header = format!(
                        "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: {}\r\nX-Helpie-Captured-At: {}\r\nX-Helpie-Capture-Target: {}\r\nConnection: close\r\n\r\n",
                        frame.png.len(), frame.captured_at_ms, safe_target
                    );
                    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));
                    if !permit.is_cancelled() && stream.write_all(header.as_bytes()).is_ok() {
                        for chunk in frame.png.chunks(64 * 1024) {
                            if permit.is_cancelled() || Instant::now() >= deadline || stream.write_all(chunk).is_err() {
                                break;
                            }
                        }
                    }
                }
                Ok(None) => {
                    let _ = stream.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                }
                Err(_) => {
                    let _ = stream.write_all(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                }
            }
        }
        #[cfg(not(windows))]
        let _ = stream.write_all(b"HTTP/1.1 501 Not Implemented\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }
    if action == "capture-stop" {
        if method != "POST" || target != "/capture-stop" || supplied_generation.is_none() {
            let _ = stream.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        #[cfg(windows)]
        app.state::<capture::CaptureGate>().cancel_generation(supplied_generation.unwrap());
        let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }
    if action == "capture-status" {
        if method != "GET" || target != "/capture-status" {
            let _ = stream.write_all(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        #[cfg(windows)]
        let generation = app.state::<capture::CaptureGate>().generation();
        #[cfg(not(windows))]
        let generation = 0;
        let header = format!(
            "HTTP/1.1 200 OK\r\nContent-Length: 0\r\nX-Helpie-Companion-Active: {}\r\nX-Helpie-Capture-Generation: {}\r\nConnection: close\r\n\r\n",
            if COMPANION_ACTIVE.load(Ordering::Acquire) { "yes" } else { "no" }, generation
        );
        let _ = stream.write_all(header.as_bytes());
        return;
    }
    if !matches!(
        action.as_str(),
        "full" | "focus" | "settings" | "companion" | "desk-chat" | "desk-notes" | "expand-chat" | "hide-chat" | "tiny" | "hide-tiny" | "overlay" | "hide-overlay" | "desktop-action" | "hide-desktop-action" | "quit"
    ) {
        let _ = stream
            .write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }

    if method != "GET" {
        let _ = stream.write_all(
            b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        );
        return;
    }

    match action.as_str() {
        "full" | "focus" => show_main(app, port, true),
        "settings" => {
            show_main_at(app, port, true, true);
        },
        "companion" => show_companion(app, port),
        "desk-chat" | "desk-notes" => {
            let _guard = DESK_PANEL_OPERATIONS.lock().unwrap_or_else(|e| e.into_inner());
            if !show_desk_panel(app, port, &action) {
                let _ = stream.write_all(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                return;
            }
        }
        "expand-chat" | "hide-chat" => {
            let _guard = DESK_PANEL_OPERATIONS.lock().unwrap_or_else(|e| e.into_inner());
            let success = app.get_webview_window("desk-chat").is_some_and(|window| {
                if action == "hide-chat" {
                    window.hide().is_ok()
                } else {
                    if !chat_can_expand(window.is_visible().unwrap_or(false), COMPANION_ACTIVE.load(Ordering::Relaxed)) {
                        return false;
                    }
                    let success = window.set_size(tauri::LogicalSize::new(440.0, 360.0)).is_ok();
                    if success { CHAT_EXPANDED.store(true, Ordering::Relaxed); }
                    success
                }
            });
            if !success {
                let _ = stream.write_all(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                return;
            }
        }
        "tiny" => show_tiny(app, port),
        "hide-tiny" => hide_tiny(app),
        "overlay" => show_overlay(app, port),
        "hide-overlay" => hide_overlay(app),
        "desktop-action" => {
            if !show_desktop_action(app, port) {
                let _ = stream.write_all(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                return;
            }
        }
        "hide-desktop-action" => {
            if let Some(window) = app.get_webview_window("desktop-action") {
                hide_without_activation(&window);
            }
        }
        "quit" => app.exit(0),
        _ => {}
    }

    let _ =
        stream.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok");
}

fn token_matches(supplied: &str, expected: &str) -> bool {
    if supplied.len() != expected.len() {
        return false;
    }
    supplied
        .bytes()
        .zip(expected.bytes())
        .fold(0u8, |difference, (left, right)| difference | (left ^ right))
        == 0
}

#[cfg(test)]
mod control_tests {
    use super::{chat_can_expand, desktop_action_rect_in_work_area, health_request, read_control_headers, TcpListener, TcpStream};
    use std::io::Write;
    use std::thread;
    use std::time::Duration;

    #[test]
    fn expansion_requires_visible_chat_and_active_companion() {
        assert!(chat_can_expand(true, true));
        assert!(!chat_can_expand(false, true));
        assert!(!chat_can_expand(true, false));
        assert!(!chat_can_expand(false, false));
    }

    #[test]
    fn desktop_stop_control_must_fit_inside_work_area() {
        let work = [-1920, 0, 0, 1040];
        assert!(desktop_action_rect_in_work_area([-280, 970, -30, 1024], work));
        assert!(!desktop_action_rect_in_work_area([-280, 1000, -30, 1054], work));
        assert!(!desktop_action_rect_in_work_area([10, 10, 260, 64], work));
        assert!(!desktop_action_rect_in_work_area([-280, 970, -280, 1024], work));
        assert!(!desktop_action_rect_in_work_area([0, 0, 1, 1], [0, 0, 0, 0]));
    }

    /// Regression: the backend answers 421 to any Host that is not exactly
    /// `127.0.0.1:<port>`, so a port-less Host silently stopped the shell from
    /// starting its own backend.
    #[test]
    fn health_probe_sends_the_port_in_the_host_header() {
        let request = health_request(58538);
        assert!(
            request.contains("Host: 127.0.0.1:58538\r\n"),
            "health probe must send the port in Host: {request:?}"
        );
        assert!(request.starts_with("GET /api/health HTTP/1.1\r\n"));
    }

    #[test]
    fn fragmented_control_header_is_reassembled() {
        let listener = TcpListener::bind(("127.0.0.1", 0)).expect("bind test listener");
        let address = listener.local_addr().expect("read test address");
        let sender = thread::spawn(move || {
            let mut client = TcpStream::connect(address).expect("connect test client");
            client
                .write_all(b"GET /tiny HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Helpie-Control-")
                .expect("send first header fragment");
            thread::sleep(Duration::from_millis(25));
            client
                .write_all(b"Token: test-token\r\nConnection: close\r\n\r\n")
                .expect("send second header fragment");
        });

        let (mut stream, _) = listener.accept().expect("accept test client");
        let header = read_control_headers(&mut stream).expect("reassemble full header");
        sender.join().expect("finish test sender");
        let header = String::from_utf8(header).expect("valid UTF-8 header");
        assert!(header.contains("X-Helpie-Control-Token: test-token"));
        assert!(header.ends_with("\r\n\r\n"));
    }
}

// --------------------------------------------------------------------------- //
//  Boot sequence
// --------------------------------------------------------------------------- //
fn show_error(app: &AppHandle, title: &str, detail: &str) {
    log(&format!("ERROR {title}: {detail}"));
    USER_SHOWED.store(true, Ordering::Relaxed);

    let Some(window) = app.get_webview_window("main") else {
        return;
    };
    // The splash page may not have parsed yet when boot fails, so retry until
    // the card exists instead of silently doing nothing.
    let script = format!(
        r#"(function(){{
  var tries = 0;
  function paint() {{
    var card = document.querySelector('.card');
    if (!card) {{
      if (tries++ < 60) setTimeout(paint, 250);
      return;
    }}
    card.innerHTML =
      '<div class="mark" style="background:linear-gradient(145deg,#b91c1c,#7f1d1d)">!</div>' +
      '<h1>{title}</h1>' +
      '<p style="max-width:340px;line-height:1.55">{detail}</p>' +
      '<p style="margin-top:16px;font-size:11px;color:#6b7280">Details: %APPDATA%\Helpie\shell.log</p>';
  }}
  paint();
}})();"#
    );
    let _ = window.eval(&script);
    let _ = window.show();
    let _ = window.set_focus();
}

fn boot(app: AppHandle) {
    log("boot: start");
    cleanup_legacy_sidecar();

    // Reuse an already running backend instead of starting a second one.
    if let Some(existing) = read_port_file() {
        log(&format!(
            "boot: probing existing backend on port {existing}"
        ));
        if http_ok(existing) {
            log("boot: reusing running backend");
            if let Some(state) = app.try_state::<Backend>() {
                *state.port.lock().unwrap() = existing;
            }
            show_main(&app, existing, false);
            return;
        }
    }

    let sidecar = sidecar_path();
    match sidecar.as_ref() {
        Some(path) => log(&format!("boot: sidecar at {}", path.display())),
        None => log(&format!(
            "boot: sidecar not found next to {}",
            std::env::current_exe()
                .map(|path| path.display().to_string())
                .unwrap_or_else(|_| "?".into())
        )),
    }

    let port = free_port();
    let Some(control_token) = new_control_token() else {
        show_error(
            &app,
            "Helpie could not start",
            "Secure window control could not be initialized.",
        );
        return;
    };
    let _ = PAPER_CONTROL_TOKEN.set(control_token.clone());
    let control = start_control(app.clone(), port, control_token.clone()).unwrap_or(0);
    log(&format!(
        "boot: backend port {port}, control port {control}"
    ));

    let _ = std::fs::create_dir_all(data_dir());
    if control > 0 {
        let _ = std::fs::write(data_dir().join("control_port.txt"), control.to_string());
    }

    let child = spawn_backend(port, control, &control_token);
    if child.is_none() {
        show_error(
            &app,
            "Helpie could not start",
            "The assistant engine is missing from the installation. \
             Reinstall Helpie from the latest release and try again.",
        );
        return;
    }
    if let Some(state) = app.try_state::<Backend>() {
        *state.child.lock().unwrap() = child;
        *state.port.lock().unwrap() = port;
    }

    // A folder build starts in a second or two; 60 s still covers a cold start
    // on a slow disk without leaving the user staring at a spinner.
    let deadline = Instant::now() + Duration::from_secs(60);
    let mut healthy = false;
    while Instant::now() < deadline {
        if http_ok(port) {
            healthy = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(400));
    }

    if !healthy {
        log("boot: backend never answered /api/health");
        show_error(
            &app,
            "Helpie could not start",
            "The assistant engine did not respond in time. \
             Your antivirus may have blocked it, or another program is using the required port. \
             Restart your computer and try again.",
        );
        return;
    }

    log("boot: backend healthy");
    show_main(&app, port, false);
}

#[cfg(windows)]
fn message_box(title: &str, body: &str) {
    use std::os::windows::ffi::OsStrExt;

    #[link(name = "user32")]
    extern "system" {
        fn MessageBoxW(
            hwnd: *mut std::ffi::c_void,
            text: *const u16,
            caption: *const u16,
            utype: u32,
        ) -> i32;
    }

    let wide = |value: &str| -> Vec<u16> {
        std::ffi::OsStr::new(value)
            .encode_wide()
            .chain(std::iter::once(0))
            .collect()
    };
    let text = wide(body);
    let caption = wide(title);
    // MB_ICONERROR | MB_SETFOREGROUND
    unsafe {
        MessageBoxW(
            std::ptr::null_mut(),
            text.as_ptr(),
            caption.as_ptr(),
            0x0000_0010 | 0x0001_0000,
        );
    }
}

#[cfg(not(windows))]
fn message_box(title: &str, body: &str) {
    eprintln!("{title}: {body}");
}

fn main() {
    let builder = tauri::Builder::default()
        .manage(Backend {
            child: Mutex::new(None),
            port: Mutex::new(0),
        })
        .manage(OverlayWindows {
            handles: Mutex::new(Vec::new()),
        });
    #[cfg(windows)]
    let builder = builder.manage(capture::CaptureGate::default());
    builder
        .setup(|app| {
            let handle = app.handle().clone();
            let args: Vec<String> = std::env::args().collect();
            let hidden = args.iter().any(|arg| arg == "--hidden");
            START_HIDDEN.store(hidden, Ordering::Relaxed);

            let _ = std::fs::create_dir_all(data_dir());
            // Fresh log per launch so the file cannot grow without bound.
            let _ = std::fs::write(data_dir().join("shell.log"), "");
            log(&format!(
                "start: v{} args={:?} hidden={}",
                env!("CARGO_PKG_VERSION"),
                args,
                hidden
            ));

            let window =
                match WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                    .title("Helpie")
                    .inner_size(MAIN_W, MAIN_H)
                    .min_inner_size(760.0, 520.0)
                    .center()
                    .focused(false).visible(false)
                    .build()
                {
                    Ok(window) => window,
                    Err(err) => {
                        log(&format!("fatal: could not create main window: {err}"));
                        message_box(
                            "Helpie could not start",
                            &format!(
                                "Helpie could not open its window.\n\n{err}\n\n\
                             This usually means Microsoft Edge WebView2 is missing or \
                             damaged. Install it from\n\
                             https://go.microsoft.com/fwlink/p/?LinkId=2124703\n\
                             then start Helpie again."
                            ),
                        );
                        std::process::exit(1);
                    }
                };

            if hidden {
                let _ = window.hide();
            }

            if let Err(err) = setup_tray(app.handle()) {
                log(&format!("tray: {err}"));
            }

            std::thread::spawn(move || boot(handle));
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label().starts_with("paper-") && matches!(event, WindowEvent::CloseRequested { .. } | WindowEvent::Destroyed) {
                if let Some(port) = current_port(window.app_handle()) {
                    let label = window.label().to_owned();
                    std::thread::spawn(move || notify_paper_closed(port, &label));
                }
            }
            if window.label() == "main" {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    let _ = window.hide();
                }
            }
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|err| {
            log(&format!("fatal: {err}"));
            message_box("Helpie could not start", &format!("{err}"));
            std::process::exit(1);
        })
        .run(|app, event| {
            if matches!(event, tauri::RunEvent::Exit) {
                if let Some(state) = app.try_state::<Backend>() {
                    if let Some(mut child) = state.child.lock().unwrap().take() {
                        let _ = child.kill();
                    }
                }
                #[cfg(windows)]
                if let Some(session) = app.try_state::<capture::CaptureGate>() {
                    session.cancel();
                }
            }
        });
}
