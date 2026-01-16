use std::sync::Mutex;
use std::thread;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};
use device_query::{DeviceQuery, DeviceState};

struct HitState {
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    enabled: bool,
}

// Wrapper for Mutex to be managed by Tauri
struct AppState(Mutex<HitState>);

#[tauri::command]
fn set_hit_area(state: tauri::State<AppState>, x: f64, y: f64, w: f64, h: f64, enabled: bool) {
    let mut hit = state.0.lock().unwrap();
    hit.x = x;
    hit.y = y;
    hit.w = w;
    hit.h = h;
    hit.enabled = enabled;
}

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(AppState(Mutex::new(HitState {
            x: 0.0,
            y: 0.0,
            w: 0.0,
            h: 0.0,
            enabled: false,
        })))
        .setup(|app| {
            let handle = app.handle().clone();
            
            thread::spawn(move || {
                let device_state = DeviceState::new();
                let mut last_ignore = false; // Initial state assumption
                
                // Polling loop
                loop {
                    thread::sleep(Duration::from_millis(50));
                    
                    let window = match handle.get_webview_window("main") {
                        Some(w) => w,
                        None => continue,
                    };
                    
                    // Get window position in physical pixels
                    let win_pos = match window.outer_position() {
                        Ok(p) => p,
                        Err(_) => continue,
                    };

                    // Scale factor might be needed if frontend sends logical pixels but outer_position is physical
                    // However, let's assume frontend sends physical pixels or we handle scaling.
                    // Usually frontend getBounds() is in logical pixels (CSS pixels).
                    // outer_position() is physical.
                    // We need to convert.
                    let scale_factor = match window.scale_factor() {
                        Ok(s) => s,
                        Err(_) => 1.0,
                    };
                    
                    // Get Global Mouse Position
                    let mouse = device_state.get_mouse();
                    let mx = mouse.coords.0 as f64;
                    let my = mouse.coords.1 as f64;
                    
                    // Get Hit Area (Logic Pixels from Frontend)
                    let (hx, hy, hw, hh, enabled) = {
                        let s = handle.state::<AppState>();
                        let guard = s.0.lock().unwrap();
                        (guard.x, guard.y, guard.w, guard.h, guard.enabled)
                    };
                    
                    if !enabled {
                        // If model not loaded, ensure we capture events (or pass through? logic says capture for menu/debug)
                        // Or simply do nothing and let frontend decide initial state.
                        // For now, let's ensure interactive if not enabled (safe default)
                        if last_ignore {
                            let _ = window.set_ignore_cursor_events(false);
                            let _ = handle.emit("hit_status_change", true); // true means hit (not ignored)
                            last_ignore = false;
                        }
                        continue;
                    }
                    
                    // Convert Hit Area to Physical Pixels
                    let phys_x = win_pos.x as f64 + (hx * scale_factor);
                    let phys_y = win_pos.y as f64 + (hy * scale_factor);
                    let phys_w = hw * scale_factor;
                    let phys_h = hh * scale_factor;
                    
                    // Check Intersection
                    // Add a small buffer for smoother entry
                    let buffer = 5.0 * scale_factor;
                    
                    let in_hit_area = mx >= (phys_x - buffer) && 
                                      mx <= (phys_x + phys_w + buffer) && 
                                      my >= (phys_y - buffer) && 
                                      my <= (phys_y + phys_h + buffer);
                    
                    let should_ignore = !in_hit_area;
                    
                    if should_ignore != last_ignore {
                        // Apply State
                        if let Err(e) = window.set_ignore_cursor_events(should_ignore) {
                            eprintln!("Failed to set ignore cursor events: {}", e);
                        } else {
                            last_ignore = should_ignore;
                            // Notify Frontend: is_hit = !should_ignore
                            let _ = handle.emit("hit_status_change", !should_ignore);
                        }
                    }
                }
            });
            
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![greet, set_hit_area])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
