#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

# systemd restarts this process whenever it exits. Sleeping keeps the unit
# from launching go2rtc again until this file is removed.
if [[ -f "$APP_DIR/disabled" ]]; then
  echo "camera-viewer is disabled. Remove $APP_DIR/disabled to turn it back on." >&2
  exec sleep infinity
fi

if [[ ! -f "$APP_DIR/config.env" ]]; then
  cp "$APP_DIR/config.env.example" "$APP_DIR/config.env"
  echo "Created $APP_DIR/config.env from example." >&2
fi

# shellcheck disable=SC1091
set -a
source "$APP_DIR/config.env"
set +a

RTSP_URL="${RTSP_URL:-rtsp://192.168.3.27:554/live/ch00_0}"
RTSP_TRANSPORT="${RTSP_TRANSPORT:-tcp}"
HTTP_LISTEN="${HTTP_LISTEN:-:1984}"
WEBRTC_LISTEN="${WEBRTC_LISTEN:-:8555}"
WEBRTC_CANDIDATE="${WEBRTC_CANDIDATE:-192.168.3.42:8555}"
STREAM_NAME="${STREAM_NAME:-cam}"
RESTART_DELAY="${RESTART_DELAY:-3}"
CAMERA_CHECK_INTERVAL="${CAMERA_CHECK_INTERVAL:-300}"
USB_STREAM="${USB_STREAM:-usb}"
USB_VIDEO="${USB_VIDEO:-/dev/video0}"
USB_INPUT_FORMAT="${USB_INPUT_FORMAT:-mjpeg}"
USB_SIZE="${USB_SIZE:-1920x1080}"
USB_FPS="${USB_FPS:-30}"
# Unset means the camera mic. An empty value in config.env means video only.
if [[ ! -v USB_AUDIO ]]; then
  USB_AUDIO="plughw:Webcam,0"
fi

GO2RTC="$APP_DIR/bin/go2rtc"
if [[ ! -x "$GO2RTC" ]]; then
  echo "go2rtc not found at $GO2RTC. Run install.sh on the Pi first." >&2
  exit 1
fi

# ffmpeg pulls over RTSP TCP (prefer_tcp is go2rtc's default input template) and
# re-packages the camera's AAC, which browsers reject when passed through as-is.
# Video is copied, so this costs almost no CPU.
MAIN_SRC="ffmpeg:${RTSP_URL}#video=copy#audio=aac"
if [[ "$RTSP_TRANSPORT" == "udp" ]]; then
  MAIN_SRC="ffmpeg:${RTSP_URL}#video=copy#audio=aac#input=-rtsp_transport udp -i {input}"
fi

# WebRTC cannot carry AAC, so keep an Opus branch for it.
OPUS_SRC="ffmpeg:${STREAM_NAME}#audio=opus"
# Used only for /api/frame.jpeg snapshots and the MJPEG fallback.
MJPEG_SRC="ffmpeg:${STREAM_NAME}#video=mjpeg"

# USB camera is MJPEG 4:2:2. One ffmpeg opens the device and hardware-encodes
# H264 (the Pi encoder needs yuv420p). Writing annexb to a pipe keeps SPS/PPS
# on every keyframe. The RTSP muxer keeps them only on the first frame, so a
# viewer who joins later cannot decode the picture.
USB_VIDEO_SRC="exec:ffmpeg -hide_banner -v error -fflags nobuffer -flags low_delay -f v4l2 -input_format ${USB_INPUT_FORMAT} -video_size ${USB_SIZE} -framerate ${USB_FPS} -i ${USB_VIDEO} -c:v h264_v4l2m2m -pix_fmt:v yuv420p -num_output_buffers 32 -num_capture_buffers 32 -g 50 -bf 0 -b:v 3M -an -f h264 -"
USB_MJPEG_SRC="ffmpeg:${USB_STREAM}#video=mjpeg"
USB_BLOCK="  ${USB_STREAM}:"$'\n'"    - \"${USB_VIDEO_SRC}\""
if [[ -n "$USB_AUDIO" ]]; then
  USB_AUDIO_SRC="ffmpeg:device?audio=${USB_AUDIO}&channels=1#audio=aac"
  # The AAC track is realtime, but a plain opus transcode reads its RTP clock
  # as 90 kHz and plays the mic at ~1.9x speed. async uses the wall clock.
  USB_OPUS_SRC="ffmpeg:${USB_STREAM}#audio=opus/mic#async"
  USB_BLOCK+=$'\n'"    - \"${USB_AUDIO_SRC}\""
  USB_BLOCK+=$'\n'"    - \"${USB_OPUS_SRC}\""
fi
USB_BLOCK+=$'\n'"    - \"${USB_MJPEG_SRC}\""

python3 - "$APP_DIR/www/sources.json" "$STREAM_NAME" "$USB_STREAM" <<'PY'
import json, sys
path, ip_id, usb_id = sys.argv[1:]
with open(path, "w", encoding="utf-8") as f:
    json.dump(
        [
            {"id": ip_id, "label": "IP camera"},
            {"id": usb_id, "label": "USB camera"},
        ],
        f,
        indent=2,
    )
    f.write("\n")
PY

cat > "$APP_DIR/go2rtc.yaml" <<EOF
api:
  listen: "${HTTP_LISTEN}"
  origin: "*"
  static_dir: "${APP_DIR}/www"

rtsp:
  listen: ":8554"

webrtc:
  listen: "${WEBRTC_LISTEN}"
  candidates:
    - ${WEBRTC_CANDIDATE}

ffmpeg:
  # Stock template feeds yuvj422p into the Pi encoder, which only accepts yuv420p.
  h264/v4l2m2m: "-c:v h264_v4l2m2m -pix_fmt:v yuv420p -num_output_buffers 32 -num_capture_buffers 32 -g 50 -bf 0 -b:v 3M"
  # Mic is mono. Keep opus mono so the browser does not play a doubled channel.
  opus/mic: "-c:a libopus -application:a lowdelay -ar:a 48000 -ac:a 1"

streams:
  ${STREAM_NAME}:
    - "${MAIN_SRC}"
    - "${OPUS_SRC}"
    - "${MJPEG_SRC}"
${USB_BLOCK}
EOF

echo "Camera viewer listening on http://$(hostname -I 2>/dev/null | awk '{print $1}'):${HTTP_LISTEN#:}/" >&2
echo "IP camera: $RTSP_URL (transport=$RTSP_TRANSPORT)" >&2
echo "USB camera: $USB_VIDEO ${USB_SIZE}@${USB_FPS} ${USB_INPUT_FORMAT}" >&2
echo "If the camera is off, checking every ${CAMERA_CHECK_INTERVAL}s" >&2

chmod +x "$APP_DIR/watch-camera.sh" 2>/dev/null || true
"$APP_DIR/watch-camera.sh" &
WATCH_PID=$!

stop_children() {
  kill "$WATCH_PID" 2>/dev/null || true
  if [[ -n "${GO2RTC_PID:-}" ]]; then
    kill "$GO2RTC_PID" 2>/dev/null || true
  fi
}
# Exit on the signal. A trap that only kills the child lets the loop start
# go2rtc again while systemd is waiting for this process to stop.
on_signal() {
  stop_children
  exit 0
}
trap on_signal INT TERM
trap stop_children EXIT

while true; do
  "$GO2RTC" -c "$APP_DIR/go2rtc.yaml" &
  GO2RTC_PID=$!
  echo "$GO2RTC_PID" > "$APP_DIR/go2rtc.pid"
  wait "$GO2RTC_PID" || true
  echo "go2rtc exited; restarting in ${RESTART_DELAY}s" >&2
  sleep "$RESTART_DELAY"
done
