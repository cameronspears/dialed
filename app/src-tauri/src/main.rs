// Dialed desktop shell: runs the tuner core (Python, JSON lines on
// stdin/stdout, see dialed/ui.py) and relays its events to the wizard.
// Safety lives in the core: the shell only forwards the user's answers.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter, Manager, State, WindowEvent};

static RUN: AtomicU64 = AtomicU64::new(0);

#[derive(Default)]
struct Core {
    child: Arc<Mutex<Option<Child>>>,
    stdin: Mutex<Option<ChildStdin>>,
}

/// The bundled core next to the app binary, or in development the repo's
/// Python (`DIALED_PYTHON`, else `.venv`) running `-m dialed.run`.
fn core_command(demo: Option<&str>) -> Command {
    let exe_dir = std::env::current_exe().ok().and_then(|p| p.parent().map(PathBuf::from));
    let name = if cfg!(windows) { "dialed-core.exe" } else { "dialed-core" };
    let mut cmd = match exe_dir.map(|d| d.join(name)).filter(|p| p.is_file()) {
        Some(bundled) => Command::new(bundled),
        None => {
            let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
            let venv = if cfg!(windows) { ".venv/Scripts/python.exe" } else { ".venv/bin/python" };
            let py = std::env::var("DIALED_PYTHON").map(PathBuf::from).unwrap_or(root.join(venv));
            let mut c = Command::new(py);
            c.args(["-m", "dialed.run"]).current_dir(root);
            c
        }
    };
    cmd.arg("--json");
    if let Some(layout) = demo {
        cmd.args(["--demo", layout]);
    }
    cmd.env("PYTHONUNBUFFERED", "1");
    cmd
}

/// Ask the core to stop (it puts the speaker back as it was), then make sure.
fn stop_core(core: &Core) {
    if let Some(mut stdin) = core.stdin.lock().unwrap().take() {
        let _ = stdin.write_all(b"{\"type\":\"cancel\"}\n");
    }
    let deadline = Instant::now() + Duration::from_secs(8);
    loop {
        let mut guard = core.child.lock().unwrap();
        let Some(child) = guard.as_mut() else { return };
        if matches!(child.try_wait(), Ok(Some(_))) || Instant::now() > deadline {
            let _ = child.kill();
            let _ = child.wait();
            *guard = None;
            return;
        }
        drop(guard);
        thread::sleep(Duration::from_millis(50));
    }
}

#[tauri::command]
fn start(app: AppHandle, core: State<Core>, demo: Option<String>) -> Result<u64, String> {
    stop_core(&core);
    let run = RUN.fetch_add(1, Ordering::SeqCst) + 1;
    let mut cmd = core_command(demo.as_deref());
    if let Ok(dir) = app.path().app_data_dir() {
        let _ = std::fs::create_dir_all(&dir);
        cmd.env("DIALED_DATA", dir);
    }
    let mut child = cmd
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Dialed's tuner didn't start ({e}). Reinstall Dialed."))?;
    let out = child.stdout.take().unwrap();
    let err = child.stderr.take().unwrap();
    *core.stdin.lock().unwrap() = child.stdin.take();
    *core.child.lock().unwrap() = Some(child);

    let a = app.clone();
    let slot = core.child.clone();
    thread::spawn(move || {
        for line in BufReader::new(out).lines().map_while(Result::ok) {
            let _ = a.emit("core", line);
        }
        let code = slot.lock().unwrap().as_mut().and_then(|c| c.wait().ok()).and_then(|s| s.code());
        let _ = a.emit("core-exit", serde_json::json!({ "run": run, "code": code }));
    });
    thread::spawn(move || {
        for line in BufReader::new(err).lines().map_while(Result::ok) {
            eprintln!("[core] {line}");
        }
    });
    Ok(run)
}

#[tauri::command]
fn send(core: State<Core>, message: serde_json::Value) -> Result<(), String> {
    let mut guard = core.stdin.lock().unwrap();
    let stdin = guard.as_mut().ok_or("The tuner isn't running.")?;
    writeln!(stdin, "{message}").and_then(|_| stdin.flush()).map_err(|e| e.to_string())
}

#[tauri::command]
fn stop(core: State<Core>) {
    stop_core(&core);
}

/// Open a report the core wrote (PNG or JSON) in the system viewer.
#[tauri::command]
fn open_report(path: String) -> Result<(), String> {
    let p = PathBuf::from(&path);
    let ok = p.is_file() && matches!(p.extension().and_then(|e| e.to_str()), Some("png" | "json"));
    if !ok {
        return Err("Report not found.".into());
    }
    let status = if cfg!(target_os = "macos") {
        Command::new("open").arg(&p).status()
    } else if cfg!(windows) {
        Command::new("explorer").arg(&p).status()
    } else {
        Command::new("xdg-open").arg(&p).status()
    };
    status.map(|_| ()).map_err(|e| e.to_string())
}

fn main() {
    tauri::Builder::default()
        .manage(Core::default())
        .invoke_handler(tauri::generate_handler![start, send, stop, open_report])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { .. } = event {
                // closing mid-run is a "no": the core restores the speaker first
                stop_core(&window.state::<Core>());
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Dialed");
}
