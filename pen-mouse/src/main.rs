//! `penmoused` — 120fps Global-Shutter OV7251 Macro Optical Stylus Mouse Daemon
//! for Sogou S10 (`TR205`, Rockchip RK3326 `aarch64` Linux 4.4.189).
//! 100% pure Rust `std` (zero third-party Cargo dependencies).

mod config;
mod flow;
mod gesture;
mod input;
mod led;
mod transport;
mod v4l2;

use std::env;
use std::sync::atomic::Ordering;
use std::sync::mpsc;
use std::time::{Duration, Instant};

use config::{ConfigWatcher, MOUSE_CONFIG_PATH, MouseConfig, MousePacket};
use flow::OpticalFlowTracker;
use gesture::GestureEngine;
use input::{RawInputEvent, StockOsGuard};
use led::{CameraLed, SHUTDOWN_REQUESTED, install_signal_handlers};
use transport::MouseUdpSender;
use v4l2::{CameraOpenParams, V4l2Camera, fourcc_to_string};

fn main() {
    let args: Vec<String> = env::args().collect();
    let mut cfg_path = MOUSE_CONFIG_PATH.to_string();
    let mut allow_with_dicpen = false;
    let mut verbose = false;
    let mut probe_mode = false;

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--config" | "-c" => {
                if i + 1 < args.len() {
                    cfg_path = args[i + 1].clone();
                    i += 1;
                }
            }
            "--allow-with-dicpen" => {
                allow_with_dicpen = true;
            }
            "--verbose" | "-v" => {
                verbose = true;
            }
            "--probe" => {
                probe_mode = true;
            }
            "--print-default-config" => {
                print!("{}", MouseConfig::default().to_pretty_json());
                return;
            }
            "--version" | "-V" => {
                println!("penmoused {}", env!("CARGO_PKG_VERSION"));
                return;
            }
            "--help" | "-h" => {
                print_help();
                return;
            }
            _ => {}
        }
        i += 1;
    }

    install_signal_handlers();
    let cfg = MouseConfig::load_or_init(&cfg_path);

    if probe_mode {
        std::process::exit(run_hardware_probe(&cfg));
    }

    if let Err(e) = run_daemon(cfg, &cfg_path, allow_with_dicpen, verbose) {
        eprintln!("[penmoused] Fatal error: {}", e);
        std::process::exit(1);
    }
}

fn print_help() {
    println!(
        "penmoused {} — 120fps OV7251 Macro Optical Stylus Mouse Daemon\n\
         Usage:\n\
         \x20 penmoused [OPTIONS]\n\n\
         Options:\n\
         \x20 -c, --config <PATH>       Path to mouse_config.json (default: {})\n\
         \x20     --probe               Run 1s V4L2 + camera-led + SQUAL hardware probe and exit\n\
         \x20     --allow-with-dicpen   Do not auto-yield when /oem/bin/dicpen is running\n\
         \x20 -v, --verbose             Print 1Hz FPS, SQUAL, and gesture diagnostics\n\
         \x20     --print-default-config Print default mouse_config.json\n\
         \x20 -V, --version             Print version",
        env!("CARGO_PKG_VERSION"),
        MOUSE_CONFIG_PATH
    );
}

fn build_cam_params(cfg: &MouseConfig) -> CameraOpenParams {
    CameraOpenParams {
        device: cfg.video_device.clone(),
        crop_left: cfg.crop_left,
        crop_top: cfg.crop_top,
        crop_width: cfg.crop_width,
        crop_height: cfg.crop_height,
        width: cfg.frame_width,
        height: cfg.frame_height,
        fps: cfg.fps,
    }
}

/// 1-second hardware self-check (`penmoused --probe`) for `@verifier`.
fn run_hardware_probe(cfg: &MouseConfig) -> i32 {
    eprintln!("[probe] Opening camera {} & pulsing {}...", cfg.video_device, cfg.led_path);
    let mut led = CameraLed::new(&cfg.led_path);
    led.on(cfg.led_brightness);

    let params = build_cam_params(cfg);
    let mut cam = match V4l2Camera::open_and_start(&params) {
        Ok(c) => c,
        Err(e) => {
            led.off();
            println!("{{\"ok\":false,\"error\":\"{}\"}}", e.replace('"', "'"));
            return 1;
        }
    };

    let start = Instant::now();
    let mut frames: u32 = 0;
    let mut last_squal: u32 = 0;
    let mut last_mean: u8 = 0;
    let mut fmt_str = String::from("NV12");
    let mut actual_w = cfg.frame_width as usize;
    let mut actual_h = cfg.frame_height as usize;

    while start.elapsed() < Duration::from_millis(800)
        && !SHUTDOWN_REQUESTED.load(Ordering::Relaxed)
    {
        match cam.poll_latest_frame(20, |luma, info| {
            frames += 1;
            actual_w = info.width;
            actual_h = info.height;
            fmt_str = fourcc_to_string(info.pixfmt);
            let (sq, mn) =
                OpticalFlowTracker::inspect_surface(luma, info.width, info.height, info.stride);
            last_squal = sq;
            last_mean = mn;
        }) {
            Ok(_) => {}
            Err(e) => {
                led.off();
                println!("{{\"ok\":false,\"error\":\"{}\"}}", e.replace('"', "'"));
                return 1;
            }
        }
    }

    led.off();
    let secs = start.elapsed().as_secs_f32().max(0.001);
    let fps = (frames as f32) / secs;
    println!(
        "{{\"ok\":true,\"device\":\"{}\",\"width\":{},\"height\":{},\"pixfmt\":\"{}\",\"frames\":{},\"fps\":{:.1},\"mean_luma\":{},\"squal\":{}}}",
        cfg.video_device, actual_w, actual_h, fmt_str, frames, fps, last_mean, last_squal
    );
    0
}

fn run_daemon(
    mut cfg: MouseConfig,
    cfg_path: &str,
    allow_with_dicpen: bool,
    verbose: bool,
) -> Result<(), String> {
    eprintln!(
        "[penmoused] Starting optical stylus mouse daemon (video={}, {}x{}@{}fps, swap_xy={}, inv_x={}, inv_y={}, udp=:{}/:{})",
        cfg.video_device,
        cfg.frame_width,
        cfg.frame_height,
        cfg.fps,
        cfg.swap_xy,
        cfg.invert_x,
        cfg.invert_y,
        cfg.udp_port,
        cfg.local_forward_port
    );

    let mut cfg_watcher = ConfigWatcher::new(cfg_path);
    let mut led = CameraLed::new(&cfg.led_path);
    let mut udp = MouseUdpSender::new(&cfg)?;
    let mut tracker = OpticalFlowTracker::new(cfg.frame_width as usize, cfg.frame_height as usize);
    let mut gesture = GestureEngine::new();
    let mut stock_guard = StockOsGuard::new(allow_with_dicpen);

    let (ev_tx, ev_rx) = mpsc::channel::<RawInputEvent>();
    input::spawn_all_input_readers(ev_tx);

    let boot_instant = Instant::now();
    let mut cam_opt: Option<V4l2Camera> = None;
    let mut last_cam_retry: Option<Instant> = None;
    let mut last_frame_instant = Instant::now();
    let mut last_cfg_poll = Instant::now();
    let mut last_stat_log = Instant::now();
    let mut stat_frames: u32 = 0;
    let mut stat_dx: i32 = 0;
    let mut stat_dy: i32 = 0;
    let mut stat_squal: u32 = 0;
    let mut stat_luma: u8 = 0;
    let mut stat_valley: f32 = 0.0;

    let mut pkt_buf: Vec<MousePacket> = Vec::with_capacity(8);

    while !SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
        let now = Instant::now();
        let now_ms = now.duration_since(boot_instant).as_millis() as u64;

        // 1. Hot-reload /userdata/vibewand/mouse_config.json every 1s
        if now.duration_since(last_cfg_poll) >= Duration::from_secs(1) {
            last_cfg_poll = now;
            if cfg_watcher.poll_reload(&mut cfg) {
                eprintln!(
                    "[config] Hot-reloaded {} (sens={:.2}, swap_xy={}, inv_x={}, inv_y={}, led={})",
                    cfg_path,
                    cfg.sensitivity,
                    cfg.swap_xy,
                    cfg.invert_x,
                    cfg.invert_y,
                    cfg.led_brightness
                );
                led.update_path(&cfg.led_path);
                if gesture.is_mouse_active() {
                    led.on(cfg.led_brightness);
                }
                udp.sync_config(&cfg);
            }
        }

        // 2. When completely idle & camera is asleep, block quietly on input channel (0% CPU!)
        let in_post_lift_window = gesture
            .last_tip_up_ms()
            .map(|t_up| {
                now_ms.saturating_sub(t_up)
                    <= cfg.post_lift_right_click_ms.max(cfg.idle_keep_warm_ms)
            })
            .unwrap_or(false);

        if !gesture.is_mouse_active() && cam_opt.is_none() && !in_post_lift_window {
            match ev_rx.recv_timeout(Duration::from_millis(250)) {
                Ok(first_ev) => {
                    process_single_input(
                        first_ev,
                        now_ms,
                        &cfg,
                        &mut gesture,
                        &mut tracker,
                        &mut led,
                        &mut stock_guard,
                        &mut cam_opt,
                        &mut pkt_buf,
                        verbose,
                    );
                }
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }

        // 3. Drain all pending button & touch events with sub-millisecond responsiveness
        while let Ok(ev) = ev_rx.try_recv() {
            process_single_input(
                ev,
                now_ms,
                &cfg,
                &mut gesture,
                &mut tracker,
                &mut led,
                &mut stock_guard,
                &mut cam_opt,
                &mut pkt_buf,
                verbose,
            );
        }

        // 4. Advance gesture timers (e.g., Double-Tap Hold > 250ms -> Left Button Down `lb: 1`)
        let tick_ms = Instant::now().duration_since(boot_instant).as_millis() as u64;
        gesture.handle_tick(tick_ms, &cfg, &mut pkt_buf);
        flush_packets(&mut pkt_buf, &mut udp, verbose);

        // 5. Active Mouse Mode vs Warm-Hold Standby
        if gesture.is_mouse_active() {
            // Ensure V4L2 camera is open & streaming
            if cam_opt.is_none() {
                let can_try = last_cam_retry
                    .map(|t| t.elapsed() >= Duration::from_millis(250))
                    .unwrap_or(true);
                if can_try {
                    last_cam_retry = Some(Instant::now());
                    match V4l2Camera::open_and_start(&build_cam_params(&cfg)) {
                        Ok(c) => {
                            cam_opt = Some(c);
                        }
                        Err(e) => {
                            eprintln!("[v4l2] Open retry pending: {}", e);
                        }
                    }
                }
            }

            if let Some(cam) = cam_opt.as_mut() {
                match cam.poll_latest_frame(5, |luma, info| {
                    let frame_now = Instant::now();
                    let dt_s = frame_now
                        .duration_since(last_frame_instant)
                        .as_secs_f32()
                        .clamp(0.004, 0.035);
                    last_frame_instant = frame_now;

                    let ((dx, dy), diag) = tracker.process_frame(
                        luma,
                        info.width,
                        info.height,
                        info.stride,
                        dt_s,
                        &cfg,
                    );
                    stat_frames += 1;
                    stat_dx += dx;
                    stat_dy += dy;
                    stat_squal = diag.squal;
                    stat_luma = diag.mean_luma;
                    stat_valley = diag.valley_ratio;

                    let frame_ms = frame_now.duration_since(boot_instant).as_millis() as u64;
                    gesture.handle_motion(dx, dy, frame_ms, &cfg, &mut pkt_buf);
                }) {
                    Ok(_) => {}
                    Err(e) => {
                        eprintln!("[v4l2] Stream error ({}), resetting camera...", e);
                        cam_opt = None;
                    }
                }
                flush_packets(&mut pkt_buf, &mut udp, verbose);
            } else {
                std::thread::sleep(Duration::from_millis(8));
            }

            if verbose && last_stat_log.elapsed() >= Duration::from_secs(1) {
                let dt = last_stat_log.elapsed().as_secs_f32().max(0.001);
                eprintln!(
                    "[flow] {:.1} fps | squal={} luma={} snr={:.2} | net_delta=({}, {})",
                    (stat_frames as f32) / dt,
                    stat_squal,
                    stat_luma,
                    stat_valley,
                    stat_dx,
                    stat_dy
                );
                last_stat_log = Instant::now();
                stat_frames = 0;
                stat_dx = 0;
                stat_dy = 0;
            }
        } else {
            // Pen tip is lifted (`active == false`): ensure LED is OFF!
            if led.is_on() {
                led.off();
            }

            // Keep V4L2 warm for `idle_keep_warm_ms` (3000ms) so double-taps & re-lifts have 0ms wake latency,
            // then close `/dev/video0` completely for 0% CPU & zero conflict with Stock `dicpen`.
            let keep_warm = gesture
                .last_tip_up_ms()
                .map(|t_up| tick_ms.saturating_sub(t_up) < cfg.idle_keep_warm_ms)
                .unwrap_or(false);

            if keep_warm {
                if let Some(cam) = cam_opt.as_mut() {
                    // Drain buffers cleanly without running optical flow
                    if cam.poll_latest_frame(8, |_, _| {}).is_err() {
                        cam_opt = None;
                    }
                } else {
                    std::thread::sleep(Duration::from_millis(8));
                }
            } else {
                if cam_opt.take().is_some() {
                    eprintln!("[v4l2] Pen idle, released camera stream (0% CPU standby)");
                }
                std::thread::sleep(Duration::from_millis(10));
            }
        }
    }

    // Graceful shutdown cleanup: guarantee LED off & release any held mouse button!
    led.off();
    gesture.force_reset(&mut pkt_buf);
    flush_packets(&mut pkt_buf, &mut udp, verbose);
    eprintln!("[penmoused] Clean shutdown complete (LED off).");
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn process_single_input(
    ev: RawInputEvent,
    now_ms: u64,
    cfg: &MouseConfig,
    gesture: &mut GestureEngine,
    tracker: &mut OpticalFlowTracker,
    led: &mut CameraLed,
    stock_guard: &mut StockOsGuard,
    cam_opt: &mut Option<V4l2Camera>,
    pkt_buf: &mut Vec<MousePacket>,
    verbose: bool,
) {
    if stock_guard.should_yield_to_stock() {
        if gesture.is_mouse_active() || cam_opt.is_some() || led.is_on() {
            led.off();
            *cam_opt = None;
            tracker.on_disengage();
            gesture.force_reset(pkt_buf);
        }
        return;
    }

    let was_active = gesture.is_mouse_active();
    gesture.handle_input(ev, now_ms, cfg, pkt_buf);
    let now_active = gesture.is_mouse_active();

    if !was_active && now_active {
        led.on(cfg.led_brightness);
        tracker.on_engage(cfg.led_settle_frames);
        if verbose {
            eprintln!("[gesture] Pen-tip DOWN -> Mouse Active (LED={})", cfg.led_brightness);
        }
    } else if was_active && !now_active {
        led.off();
        tracker.on_disengage();
        if verbose {
            eprintln!("[gesture] Pen-tip UP -> Mouse Inactive (LED=0)");
        }
    }
}

fn flush_packets(pkt_buf: &mut Vec<MousePacket>, udp: &mut MouseUdpSender, verbose: bool) {
    if pkt_buf.is_empty() {
        return;
    }
    for pkt in pkt_buf.drain(..) {
        if verbose && (!pkt.click.is_empty() || pkt.lb != 0 || pkt.rb != 0 || pkt.wheel != 0) {
            eprintln!("[packet] {}", pkt.to_json());
        }
        udp.send_packet(&pkt);
    }
}
