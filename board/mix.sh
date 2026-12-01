#!/bin/sh
# mixed test load for sysperf on hamoa-iot-evk (runs ~10 s):
#   cpu + memory pressure (stress-ng), UFS reads (dd), display page flips (modetest)
M=/sys/kernel/tracing/trace_marker
echo "mix begin" > $M
/stress-ng --cpu 4 --vm 2 --vm-bytes 85% --timeout 8s --quiet &
dd if=/dev/sda of=/dev/null bs=1M count=1024 2>/dev/null &
(sleep 8; echo) | /modetest -M msm -s 43@110:1920x1080 -v > /dev/null 2>&1 &
sleep 4
echo "mix half" > $M
wait
echo "mix end" > $M
sleep 1
