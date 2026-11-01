use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, PhysicalPosition, RunEvent};
use tauri_plugin_autostart::MacosLauncher;
#[cfg(not(debug_assertions))]
use tauri_plugin_autostart::ManagerExt;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
/// The island stays visible to the user but disappears from screenshots and OCR, so Jarvis never
/// reads its own captions when it looks at the screen.
const WDA_EXCLUDEFROMCAPTURE: u32 = 0x11;

#[link(name = "user32")]
unsafe extern "system" {
    fn SetWindowDisplayAffinity(hwnd: *mut std::ffi::c_void, affinity: u32) -> i32;
}

/// The Python core (voice, LLM, tools). The island only renders its state.
struct Core(Mutex<Option<Child>>);

/// C:\jarvis — found by walking up from the exe (works for dev and release builds).
fn jarvis_root() -> PathBuf {
    let exe = std::env::current_exe().unwrap_or_default();
    exe.ancestors()
        .find(|d| d.join("core").join("main.py").exists())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\jarvis"))
}

fn spawn_core() -> Option<Child> {
    let root = jarvis_root();
    let logs = root.join("logs");
    std::fs::create_dir_all(&logs).ok()?;
    let log = std::fs::File::create(logs.join("core.log")).ok()?;
    Command::new(root.join(".venv").join("Scripts").join("python.exe"))
        .arg(root.join("core").join("main.py"))
        .current_dir(root.join("core"))
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUNBUFFERED", "1")
        .stdout(Stdio::from(log.try_clone().ok()?))
        .stderr(Stdio::from(log))
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .ok()
}

fn stop_core(app: &AppHandle) {
    if let Some(mut child) = app.state::<Core>().0.lock().unwrap().take() {
        // taskkill /T also stops anything the core started (e.g. ollama serve)
        let _ = Command::new("taskkill")
            .args(["/PID", &child.id().to_string(), "/T", "/F"])
            .creation_flags(CREATE_NO_WINDOW)
            .status();
        let _ = child.wait();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, None))
        .setup(|app| {
            let win = app.get_webview_window("main").unwrap();
            if let Some(m) = win.primary_monitor()? {
                let w = win.outer_size()?.width as i32;
                let x = m.position().x + (m.size().width as i32 - w) / 2;
                win.set_position(PhysicalPosition::new(x, m.position().y))?;
            }
            win.set_ignore_cursor_events(true)?;
            if let Ok(hwnd) = win.hwnd() {
                unsafe { SetWindowDisplayAffinity(hwnd.0 as _, WDA_EXCLUDEFROMCAPTURE) };
            }

            // only the installed release build registers itself to start with Windows
            #[cfg(not(debug_assertions))]
            {
                let autolaunch = app.autolaunch();
                if !autolaunch.is_enabled().unwrap_or(false) {
                    let _ = autolaunch.enable();
                }
            }

            app.manage(Core(Mutex::new(spawn_core())));

            let restart = MenuItem::with_id(app, "restart", "Перезапустить ядро", true, None::<&str>)?;
            let logs = MenuItem::with_id(app, "logs", "Открыть лог", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Выйти", true, None::<&str>)?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("J.A.R.V.I.S.")
                .menu(&Menu::with_items(app, &[&restart, &logs, &quit])?)
                .on_menu_event(|app, e| match e.id.as_ref() {
                    "restart" => {
                        stop_core(app);
                        *app.state::<Core>().0.lock().unwrap() = spawn_core();
                    }
                    "logs" => {
                        let _ = Command::new("notepad")
                            .arg(jarvis_root().join("logs").join("core.log"))
                            .spawn();
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .build(app)?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            stop_core(app);
        }
    });
}
