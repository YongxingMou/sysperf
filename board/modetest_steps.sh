#!/bin/sh
# libdrm modetest steps for sysperf (-m kms) on hamoa-iot-evk, legacy and atomic API.
# Every step is one modetest process between "MT_STEP <name> begin|end" markers.
#   legacy: "(sleep N; echo) | modetest ..." holds the mode N s; the newline ends
#           the -v flip loop and getchar(), then modetest tears down and exits
#   atomic -v never reads stdin: stopped with SIGTERM (background jobs of a
#           non-interactive shell ignore SIGINT, busybox has no timeout(1))
# usage: modetest_steps.sh [connector crtc primary overlay yuv_plane]
M=/sys/kernel/tracing/trace_marker
MT=${MODETEST:-/sysperf_bin/modetest}
C=${1:-43}
CRTC=${2:-110}
PRI=${3:-50}
OV=${4:-80}
YUV=${5:-56}
MODE=1920x1080
OUT=/sysperf_bin/modetest_steps.log
: > $OUT

mark() { echo "MT_STEP $1 $2" > $M; }

step() {
	name=$1; hold=$2; shift 2
	mark $name begin
	echo "### $name: modetest $*" >> $OUT
	( sleep $hold; echo ) | $MT "$@" >> $OUT 2>&1
	echo "### $name: exit=$?" >> $OUT
	mark $name end
	sleep 1
}

step_kill() {
	name=$1; secs=$2; shift 2
	mark $name begin
	echo "### $name: modetest $* (SIGTERM after ${secs}s)" >> $OUT
	$MT "$@" >> $OUT 2>&1 < /dev/null &
	pid=$!
	sleep $secs
	kill -TERM $pid
	wait $pid
	echo "### $name: exit=$?" >> $OUT
	mark $name end
	sleep 1
}

sleep 1
mark M0_query begin
$MT -M msm > /dev/null 2>&1
mark M0_query end
sleep 1
step M1_legacy_setcrtc 2 -M msm -s $C@$CRTC:$MODE
step M2_legacy_flip 2 -M msm -s $C@$CRTC:$MODE -v
step M3_legacy_plane 2 -M msm -s $C@$CRTC:$MODE -P $OV@$CRTC:512x512+200+200@AR24
step M4_legacy_scaled 2 -M msm -s $C@$CRTC:$MODE -P $OV@$CRTC:512x512+300+150*2@AR24
step M5_legacy_cursor 2 -M msm -s $C@$CRTC:$MODE -C
step M6_atomic_plane 2 -M msm -a -s $C@$CRTC:$MODE -P $OV@$CRTC:512x512+200+200@AR24
step M7_atomic_nv12 2 -M msm -a -s $C@$CRTC:$MODE -P $YUV@$CRTC:640x480+100+100@NV12
step_kill M8_atomic_flip 2 -M msm -a -s $C@$CRTC:$MODE -P $PRI@$CRTC:1920x1080 -v
sleep 2
