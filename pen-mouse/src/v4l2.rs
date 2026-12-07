//! Pure-Rust zero-copy `mmap` V4L2 camera capture engine for Rockchip `rkisp1_v2` (Linux 4.4 aarch64).
//!
//! Hardware-verified against Sogou S10 (`TR205`):
//! - Sensor: OmniVision `m00_b_ov7251 2-0060` (Global Shutter B&W 640x480 @ 119.11 fps, 48 MHz pixel clock)
//! - Capture node: `/dev/video0` (`rkisp1_mainpath`, `V4L2_CAP_VIDEO_CAPTURE_MPLANE`, `'NV12'`, 1 plane)
//!   and fallback `/dev/video1` (`rkisp1_selfpath`, `'GREY'` / `'NV12'` / `'YUYV'`, 1 plane)
//! - Calibrated pen-tip aperture crop on 640x480 sensor: `(left=196, top=200, width=256, height=192)`
//!   hardware-downscaled 2x by Rockchip ISP to `128x96` luma at 120 fps (`12,288` bytes Y plane).

#![allow(dead_code)]

use std::mem::size_of;

// ============================================================================
// Verified Linux UAPI V4L2 Constants & LP64 Struct Layouts (checked vs dicpen)
// ============================================================================

pub const V4L2_BUF_TYPE_VIDEO_CAPTURE: u32 = 1;
pub const V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE: u32 = 9;

pub const V4L2_MEMORY_MMAP: u32 = 1;
pub const V4L2_FIELD_NONE: u32 = 1;

pub const V4L2_CAP_VIDEO_CAPTURE: u32 = 0x0000_0001;
pub const V4L2_CAP_VIDEO_CAPTURE_MPLANE: u32 = 0x0000_1000;
pub const V4L2_CAP_STREAMING: u32 = 0x0400_0000;
pub const V4L2_CAP_DEVICE_CAPS: u32 = 0x8000_0000;

pub const V4L2_SEL_TGT_CROP: u32 = 0x0000;

pub const fn fourcc(a: u8, b: u8, c: u8, d: u8) -> u32 {
    (a as u32) | ((b as u32) << 8) | ((c as u32) << 16) | ((d as u32) << 24)
}

pub const PIX_FMT_NV12: u32 = fourcc(b'N', b'V', b'1', b'2'); // 0x3231564E
pub const PIX_FMT_NV21: u32 = fourcc(b'N', b'V', b'2', b'1');
pub const PIX_FMT_GREY: u32 = fourcc(b'G', b'R', b'E', b'Y'); // 0x59455247
pub const PIX_FMT_YUYV: u32 = fourcc(b'Y', b'U', b'Y', b'V'); // 0x56595559

// Exact AArch64 ioctl numbers verified against /oem/bin/dicpen
pub const VIDIOC_QUERYCAP: u64 = 0x8068_5600;
pub const VIDIOC_G_FMT: u64 = 0xC0D0_5604;
pub const VIDIOC_S_FMT: u64 = 0xC0D0_5605;
pub const VIDIOC_REQBUFS: u64 = 0xC014_5608;
pub const VIDIOC_QUERYBUF: u64 = 0xC058_5609;
pub const VIDIOC_QBUF: u64 = 0xC058_560F;
pub const VIDIOC_DQBUF: u64 = 0xC058_5611;
pub const VIDIOC_STREAMON: u64 = 0x4004_5612;
pub const VIDIOC_STREAMOFF: u64 = 0x4004_5613;
pub const VIDIOC_S_PARM: u64 = 0xC0CC_5616;
pub const VIDIOC_S_SELECTION: u64 = 0xC040_565F;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Capability {
    pub driver: [u8; 16],
    pub card: [u8; 32],
    pub bus_info: [u8; 32],
    pub version: u32,
    pub capabilities: u32,
    pub device_caps: u32,
    pub reserved: [u32; 3],
}

#[repr(C, packed)]
#[derive(Clone, Copy)]
pub struct V4l2PlanePixFormat {
    pub sizeimage: u32,
    pub bytesperline: u32,
    pub reserved: [u16; 6],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2PixFormat {
    pub width: u32,
    pub height: u32,
    pub pixelformat: u32,
    pub field: u32,
    pub bytesperline: u32,
    pub sizeimage: u32,
    pub colorspace: u32,
    pub priv_: u32,
    pub flags: u32,
    pub ycbcr_enc: u32,
    pub quantization: u32,
    pub xfer_func: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2PixFormatMplane {
    pub width: u32,
    pub height: u32,
    pub pixelformat: u32,
    pub field: u32,
    pub colorspace: u32,
    pub plane_fmt: [V4l2PlanePixFormat; 8],
    pub num_planes: u8,
    pub flags: u8,
    pub ycbcr_enc: u8,
    pub quantization: u8,
    pub xfer_func: u8,
    pub reserved: [u8; 7],
}

#[repr(C, align(8))]
#[derive(Clone, Copy)]
pub union V4l2FormatUnion {
    pub pix: V4l2PixFormat,
    pub pix_mp: V4l2PixFormatMplane,
    pub raw_data: [u8; 200],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Format {
    pub type_: u32,
    pub _pad: u32,
    pub fmt: V4l2FormatUnion,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2RequestBuffers {
    pub count: u32,
    pub type_: u32,
    pub memory: u32,
    pub reserved: [u32; 2],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Plane {
    pub bytesused: u32,
    pub length: u32,
    pub m_offset_or_ptr: u64,
    pub data_offset: u32,
    pub reserved: [u32; 11],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Buffer {
    pub index: u32,
    pub type_: u32,
    pub bytesused: u32,
    pub flags: u32,
    pub field: u32,
    pub _pad0: u32,
    pub timestamp_sec: i64,
    pub timestamp_usec: i64,
    pub timecode: [u8; 16],
    pub sequence: u32,
    pub memory: u32,
    pub m_offset_or_planes: u64,
    pub length: u32,
    pub reserved2: u32,
    pub reserved: u32,
    pub _pad1: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Rect {
    pub left: i32,
    pub top: i32,
    pub width: u32,
    pub height: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2Selection {
    pub type_: u32,
    pub target: u32,
    pub flags: u32,
    pub r: V4l2Rect,
    pub reserved: [u32; 9],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct V4l2StreamParm {
    pub type_: u32,
    pub parm_raw: [u8; 200],
}

// Compile-time verification of every ioctl struct byte size!
const _: () = assert!(size_of::<V4l2Capability>() == 104);
const _: () = assert!(size_of::<V4l2PlanePixFormat>() == 20);
const _: () = assert!(size_of::<V4l2PixFormatMplane>() == 192);
const _: () = assert!(size_of::<V4l2Format>() == 208);
const _: () = assert!(size_of::<V4l2RequestBuffers>() == 20);
const _: () = assert!(size_of::<V4l2Plane>() == 64);
const _: () = assert!(size_of::<V4l2Buffer>() == 88);
const _: () = assert!(size_of::<V4l2Selection>() == 64);
const _: () = assert!(size_of::<V4l2StreamParm>() == 204);

pub fn fourcc_to_string(fmt: u32) -> String {
    let bytes = fmt.to_le_bytes();
    let mut s = String::with_capacity(4);
    for &b in &bytes {
        if (32..127).contains(&b) {
            s.push(b as char);
        } else {
            s.push('?');
        }
    }
    s
}

/// Extract contiguous 8-bit luma (`width * height`) into `dst` when pixelformat is YUYV,
/// or borrow directly with zero copy when pixelformat is NV12 / NV21 / GREY and stride == width!
pub fn extract_luma_row_strided(
    raw: &[u8],
    width: usize,
    height: usize,
    stride: usize,
    pixfmt: u32,
    scratch: &mut Vec<u8>,
) -> Option<(*const u8, usize)> {
    if pixfmt == PIX_FMT_YUYV {
        let row_bytes = stride.max(width * 2);
        if raw.len() < row_bytes * height.saturating_sub(1) + width * 2 {
            return None;
        }
        scratch.resize(width * height, 0);
        for y in 0..height {
            let src_row = &raw[y * row_bytes..y * row_bytes + width * 2];
            let dst_row = &mut scratch[y * width..(y + 1) * width];
            for x in 0..width {
                dst_row[x] = src_row[x * 2];
            }
        }
        Some((scratch.as_ptr(), width))
    } else {
        // NV12 / NV21 / GREY: first `stride * height` bytes are pure 8-bit Y luma!
        let row_bytes = stride.max(width);
        let min_len = row_bytes * height.saturating_sub(1) + width;
        if raw.len() < min_len {
            return None;
        }
        Some((raw.as_ptr(), row_bytes))
    }
}

// ============================================================================
// Linux Zero-Copy `mmap` Capture Implementation
// ============================================================================

#[derive(Clone, Debug)]
pub struct CameraOpenParams {
    pub device: String,
    pub crop_left: i32,
    pub crop_top: i32,
    pub crop_width: u32,
    pub crop_height: u32,
    pub width: u32,
    pub height: u32,
    pub fps: u32,
}

#[derive(Clone, Copy, Debug)]
pub struct CameraInfo {
    pub width: usize,
    pub height: usize,
    pub stride: usize,
    pub pixfmt: u32,
    pub is_mplane: bool,
    pub sequence: u32,
}

#[cfg(target_os = "linux")]
mod linux_impl {
    use super::*;
    use std::ffi::c_void;
    use std::mem::zeroed;
    use std::ptr::null_mut;

    const O_RDWR: i32 = 2;
    const O_NONBLOCK: i32 = 0o4000;
    const PROT_READ: i32 = 1;
    const PROT_WRITE: i32 = 2;
    const MAP_SHARED: i32 = 1;
    const MAP_FAILED: *mut c_void = !0usize as *mut c_void;
    const POLLIN: i16 = 0x0001;
    const EINTR: i32 = 4;
    const EAGAIN: i32 = 11;

    #[repr(C)]
    struct PollFd {
        fd: i32,
        events: i16,
        revents: i16,
    }

    extern "C" {
        fn open(pathname: *const u8, flags: i32) -> i32;
        fn close(fd: i32) -> i32;
        fn ioctl(fd: i32, request: u64, ...) -> i32;
        fn mmap(
            addr: *mut c_void,
            length: usize,
            prot: i32,
            flags: i32,
            fd: i32,
            offset: i64,
        ) -> *mut c_void;
        fn munmap(addr: *mut c_void, length: usize) -> i32;
        fn poll(fds: *mut PollFd, nfds: u64, timeout: i32) -> i32;
        fn __errno_location() -> *mut i32;
    }

    fn last_errno() -> i32 {
        unsafe { *__errno_location() }
    }

    fn ioctl_retry<T>(fd: i32, req: u64, arg: *mut T) -> Result<(), i32> {
        loop {
            let rc = unsafe { ioctl(fd, req, arg) };
            if rc >= 0 {
                return Ok(());
            }
            let err = last_errno();
            if err != EINTR {
                return Err(err);
            }
        }
    }

    struct MmapRegion {
        ptr: *mut u8,
        len: usize,
    }

    pub struct V4l2Camera {
        fd: i32,
        buf_type: u32,
        is_mplane: bool,
        width: usize,
        height: usize,
        stride: usize,
        pixfmt: u32,
        buffers: Vec<MmapRegion>,
        streaming: bool,
        yuyv_scratch: Vec<u8>,
    }

    impl V4l2Camera {
        pub fn open_and_start(params: &CameraOpenParams) -> Result<Self, String> {
            let candidates = if params.device == "/dev/video0" {
                vec![params.device.clone(), "/dev/video1".to_string()]
            } else {
                vec![params.device.clone()]
            };

            let mut last_err = String::new();
            for dev in candidates {
                match Self::open_single(&dev, params) {
                    Ok(mut cam) => {
                        cam.start_stream()?;
                        return Ok(cam);
                    }
                    Err(e) => {
                        last_err = format!("{}: {}", dev, e);
                    }
                }
            }
            Err(last_err)
        }

        fn open_single(dev: &str, params: &CameraOpenParams) -> Result<Self, String> {
            let mut cpath = Vec::with_capacity(dev.len() + 1);
            cpath.extend_from_slice(dev.as_bytes());
            cpath.push(0);

            let fd = unsafe { open(cpath.as_ptr(), O_RDWR | O_NONBLOCK) };
            if fd < 0 {
                return Err(format!("open failed (errno={})", last_errno()));
            }

            let mut cap: V4l2Capability = unsafe { zeroed() };
            if let Err(e) = ioctl_retry(fd, VIDIOC_QUERYCAP, &mut cap) {
                unsafe { close(fd) };
                return Err(format!("VIDIOC_QUERYCAP failed (errno={})", e));
            }

            let effective_caps = if (cap.capabilities & V4L2_CAP_DEVICE_CAPS) != 0 {
                cap.device_caps
            } else {
                cap.capabilities
            };

            let is_mplane = (effective_caps & V4L2_CAP_VIDEO_CAPTURE_MPLANE) != 0;
            let is_splane = (effective_caps & V4L2_CAP_VIDEO_CAPTURE) != 0;
            if (!is_mplane && !is_splane) || (effective_caps & V4L2_CAP_STREAMING) == 0 {
                unsafe { close(fd) };
                return Err(format!("not a streaming capture node (caps=0x{:08x})", effective_caps));
            }

            let buf_type = if is_mplane {
                V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE
            } else {
                V4L2_BUF_TYPE_VIDEO_CAPTURE
            };

            // 1. Configure hardware crop selection on 640x480 OV7251 so 128x96 covers pen-tip aperture.
            // Note: on Linux 4.4 V4L2 MPLANE drivers, VIDIOC_S_SELECTION may accept either type=1 or type=9.
            for &sel_type in &[V4L2_BUF_TYPE_VIDEO_CAPTURE, buf_type] {
                let mut sel = V4l2Selection {
                    type_: sel_type,
                    target: V4L2_SEL_TGT_CROP,
                    flags: 0,
                    r: V4l2Rect {
                        left: params.crop_left,
                        top: params.crop_top,
                        width: params.crop_width,
                        height: params.crop_height,
                    },
                    reserved: [0; 9],
                };
                if ioctl_retry(fd, VIDIOC_S_SELECTION, &mut sel).is_ok() {
                    break;
                }
            }

            // 2. Negotiate pixel format (prefer NV12 on video0, GREY or NV12 on video1, fallback YUYV)
            let preferred_fmts = [PIX_FMT_NV12, PIX_FMT_GREY, PIX_FMT_YUYV];
            let mut chosen_fmt: Option<(usize, usize, usize, u32)> = None;

            for &pfmt in &preferred_fmts {
                let mut fmt: V4l2Format = unsafe { zeroed() };
                fmt.type_ = buf_type;
                if is_mplane {
                    fmt.fmt.pix_mp.width = params.width;
                    fmt.fmt.pix_mp.height = params.height;
                    fmt.fmt.pix_mp.pixelformat = pfmt;
                    fmt.fmt.pix_mp.field = V4L2_FIELD_NONE;
                    fmt.fmt.pix_mp.num_planes = 1;
                } else {
                    fmt.fmt.pix.width = params.width;
                    fmt.fmt.pix.height = params.height;
                    fmt.fmt.pix.pixelformat = pfmt;
                    fmt.fmt.pix.field = V4L2_FIELD_NONE;
                }

                if ioctl_retry(fd, VIDIOC_S_FMT, &mut fmt).is_ok() {
                    let (w, h, bpl, actual_pfmt) = unsafe {
                        if is_mplane {
                            let mp = fmt.fmt.pix_mp;
                            (
                                mp.width as usize,
                                mp.height as usize,
                                mp.plane_fmt[0].bytesperline as usize,
                                mp.pixelformat,
                            )
                        } else {
                            let sp = fmt.fmt.pix;
                            (
                                sp.width as usize,
                                sp.height as usize,
                                sp.bytesperline as usize,
                                sp.pixelformat,
                            )
                        }
                    };
                    if matches!(actual_pfmt, PIX_FMT_NV12 | PIX_FMT_NV21 | PIX_FMT_GREY | PIX_FMT_YUYV)
                        && w >= 48
                        && h >= 48
                    {
                        chosen_fmt = Some((w, h, bpl.max(w), actual_pfmt));
                        break;
                    }
                }
            }

            let Some((width, height, stride, pixfmt)) = chosen_fmt else {
                unsafe { close(fd) };
                return Err("VIDIOC_S_FMT rejected NV12/GREY/YUYV".to_string());
            };

            // 3. Best-effort frame interval hint (1 / fps); rkisp1 ov7251 subdev already runs @ 119.11fps
            let mut parm: V4l2StreamParm = unsafe { zeroed() };
            parm.type_ = buf_type;
            // v4l2_captureparm.timeperframe is at bytes 4..12 (numerator=1, denominator=fps)
            parm.parm_raw[4..8].copy_from_slice(&1u32.to_le_bytes());
            parm.parm_raw[8..12].copy_from_slice(&params.fps.max(60).to_le_bytes());
            let _ = ioctl_retry(fd, VIDIOC_S_PARM, &mut parm);

            // 4. Request 4 mmap ring buffers
            let mut req = V4l2RequestBuffers {
                count: 4,
                type_: buf_type,
                memory: V4L2_MEMORY_MMAP,
                reserved: [0; 2],
            };
            if let Err(e) = ioctl_retry(fd, VIDIOC_REQBUFS, &mut req) {
                unsafe { close(fd) };
                return Err(format!("VIDIOC_REQBUFS failed (errno={})", e));
            }
            if req.count < 2 {
                unsafe { close(fd) };
                return Err(format!("insufficient V4L2 buffers ({})", req.count));
            }

            let mut buffers: Vec<MmapRegion> = Vec::with_capacity(req.count as usize);
            for i in 0..req.count {
                let mut plane: V4l2Plane = unsafe { zeroed() };
                let mut buf: V4l2Buffer = unsafe { zeroed() };
                buf.index = i;
                buf.type_ = buf_type;
                buf.memory = V4L2_MEMORY_MMAP;
                if is_mplane {
                    buf.m_offset_or_planes = (&mut plane as *mut V4l2Plane) as u64;
                    buf.length = 1;
                }

                if let Err(e) = ioctl_retry(fd, VIDIOC_QUERYBUF, &mut buf) {
                    Self::cleanup_partial(fd, &buffers);
                    return Err(format!("VIDIOC_QUERYBUF[{}] failed (errno={})", i, e));
                }

                let (map_len, map_offset) = if is_mplane {
                    (plane.length as usize, (plane.m_offset_or_ptr & 0xFFFF_FFFF) as i64)
                } else {
                    (buf.length as usize, (buf.m_offset_or_planes & 0xFFFF_FFFF) as i64)
                };

                let ptr = unsafe {
                    mmap(
                        null_mut(),
                        map_len,
                        PROT_READ | PROT_WRITE,
                        MAP_SHARED,
                        fd,
                        map_offset,
                    )
                };
                if ptr == MAP_FAILED || ptr.is_null() {
                    let err = last_errno();
                    Self::cleanup_partial(fd, &buffers);
                    return Err(format!("mmap[{}] failed (errno={})", i, err));
                }
                buffers.push(MmapRegion {
                    ptr: ptr as *mut u8,
                    len: map_len,
                });
            }

            eprintln!(
                "[v4l2] Opened {} ({}, {}x{} stride={} fmt={} buffers={})",
                dev,
                if is_mplane { "MPLANE" } else { "SPLANE" },
                width,
                height,
                stride,
                fourcc_to_string(pixfmt),
                buffers.len()
            );

            Ok(Self {
                fd,
                buf_type,
                is_mplane,
                width,
                height,
                stride,
                pixfmt,
                buffers,
                streaming: false,
                yuyv_scratch: Vec::new(),
            })
        }

        fn cleanup_partial(fd: i32, regions: &[MmapRegion]) {
            unsafe {
                for r in regions {
                    let _ = munmap(r.ptr as *mut c_void, r.len);
                }
                let _ = close(fd);
            }
        }

        pub fn start_stream(&mut self) -> Result<(), String> {
            if self.streaming {
                return Ok(());
            }
            for i in 0..self.buffers.len() {
                self.queue_index(i as u32)?;
            }
            let mut ty = self.buf_type;
            ioctl_retry(self.fd, VIDIOC_STREAMON, &mut ty)
                .map_err(|e| format!("VIDIOC_STREAMON failed (errno={})", e))?;
            self.streaming = true;
            Ok(())
        }

        pub fn stop_stream(&mut self) {
            if self.streaming {
                let mut ty = self.buf_type;
                let _ = ioctl_retry(self.fd, VIDIOC_STREAMOFF, &mut ty);
                self.streaming = false;
            }
        }

        fn queue_index(&self, idx: u32) -> Result<(), String> {
            let mut plane: V4l2Plane = unsafe { zeroed() };
            let mut buf: V4l2Buffer = unsafe { zeroed() };
            buf.index = idx;
            buf.type_ = self.buf_type;
            buf.memory = V4L2_MEMORY_MMAP;
            if self.is_mplane {
                buf.m_offset_or_planes = (&mut plane as *mut V4l2Plane) as u64;
                buf.length = 1;
            }
            ioctl_retry(self.fd, VIDIOC_QBUF, &mut buf)
                .map_err(|e| format!("VIDIOC_QBUF[{}] failed (errno={})", idx, e))
        }

        /// Wait up to `timeout_ms` for the next camera frame, drain any stale backlog so we
        /// always process the freshest 120Hz frame, invoke `on_luma(y_slice, stride, info)`,
        /// and immediately re-queue the mmap buffer.
        pub fn poll_latest_frame<F>(&mut self, timeout_ms: i32, mut on_luma: F) -> Result<bool, String>
        where
            F: FnMut(&[u8], CameraInfo),
        {
            let mut pfd = PollFd {
                fd: self.fd,
                events: POLLIN,
                revents: 0,
            };
            let rc = unsafe { poll(&mut pfd as *mut PollFd, 1, timeout_ms) };
            if rc == 0 {
                return Ok(false);
            }
            if rc < 0 {
                let err = last_errno();
                if err == EINTR || err == EAGAIN {
                    return Ok(false);
                }
                return Err(format!("poll failed (errno={})", err));
            }
            if (pfd.revents & POLLIN) == 0 {
                return Ok(false);
            }

            let mut latest_idx: Option<(u32, usize, u32)> = None;

            // Drain all ready buffers, returning older ones right away and keeping the newest
            loop {
                let mut plane: V4l2Plane = unsafe { zeroed() };
                let mut buf: V4l2Buffer = unsafe { zeroed() };
                buf.type_ = self.buf_type;
                buf.memory = V4L2_MEMORY_MMAP;
                if self.is_mplane {
                    buf.m_offset_or_planes = (&mut plane as *mut V4l2Plane) as u64;
                    buf.length = 1;
                }

                match ioctl_retry(self.fd, VIDIOC_DQBUF, &mut buf) {
                    Ok(()) => {
                        let used = if self.is_mplane {
                            plane.bytesused as usize
                        } else {
                            buf.bytesused as usize
                        };
                        if let Some((prev_idx, _, _)) = latest_idx.replace((buf.index, used, buf.sequence)) {
                            let _ = self.queue_index(prev_idx);
                        }
                    }
                    Err(e) if e == EAGAIN => break,
                    Err(e) => return Err(format!("VIDIOC_DQBUF failed (errno={})", e)),
                }
            }

            let Some((idx, bytes_used, seq)) = latest_idx else {
                return Ok(false);
            };

            let region = &self.buffers[idx as usize];
            let valid_len = bytes_used.min(region.len).max(region.len.min(self.stride * self.height));
            let raw_slice = unsafe { std::slice::from_raw_parts(region.ptr, valid_len) };

            if let Some((luma_ptr, luma_stride)) = extract_luma_row_strided(
                raw_slice,
                self.width,
                self.height,
                self.stride,
                self.pixfmt,
                &mut self.yuyv_scratch,
            ) {
                let luma_len = luma_stride * self.height.saturating_sub(1) + self.width;
                let luma_slice = unsafe { std::slice::from_raw_parts(luma_ptr, luma_len) };
                let info = CameraInfo {
                    width: self.width,
                    height: self.height,
                    stride: luma_stride,
                    pixfmt: self.pixfmt,
                    is_mplane: self.is_mplane,
                    sequence: seq,
                };
                on_luma(luma_slice, info);
            }

            self.queue_index(idx)?;
            Ok(true)
        }
    }

    impl Drop for V4l2Camera {
        fn drop(&mut self) {
            self.stop_stream();
            unsafe {
                for r in &self.buffers {
                    let _ = munmap(r.ptr as *mut c_void, r.len);
                }
                if self.fd >= 0 {
                    let _ = close(self.fd);
                }
            }
        }
    }
}

#[cfg(target_os = "linux")]
pub use linux_impl::V4l2Camera;

// Stub for host x86_64 Windows `cargo test` compilation
#[cfg(not(target_os = "linux"))]
pub struct V4l2Camera;

#[cfg(not(target_os = "linux"))]
impl V4l2Camera {
    pub fn open_and_start(_params: &CameraOpenParams) -> Result<Self, String> {
        Err("V4L2 only available on Linux target".to_string())
    }
    pub fn poll_latest_frame<F>(&mut self, _timeout_ms: i32, _on_luma: F) -> Result<bool, String>
    where
        F: FnMut(&[u8], CameraInfo),
    {
        Ok(false)
    }
}
