#!/bin/sh
set -u

MTX_HOST="${MTX_HOST:-mediamtx}"

push_one() {
  name="$1"
  file=$(ls /videos/$1.* 2>/dev/null | head -n 1)
  if [ -n "$file" ]; then
    ffmpeg -hide_banner -loglevel warning -re -stream_loop -1 -i "$file" \
      -vf scale=1280:-2 -r 20 \
      -c:v libx264 -preset ultrafast -pix_fmt yuv420p -g 40 -an \
      -f rtsp "rtsp://$MTX_HOST:8554/$name" &
  else
    ffmpeg -hide_banner -loglevel warning -re -f lavfi \
      -i "testsrc2=size=1280x720:rate=25,drawtext=text='$1 %{localtime}':fontsize=36:fontcolor=white:box=1:boxcolor=black@0.5:x=24:y=24" \
      -c:v libx264 -preset veryfast -pix_fmt yuv420p -g 50 \
      -f rtsp "rtsp://$MTX_HOST:8554/$name" &
  fi
}

for cam in cam_3_101 cam_s_201 cam_s_202 cam_s_203 cam_s_204 cam_p_001; do
  push_one "$cam"
done

wait
