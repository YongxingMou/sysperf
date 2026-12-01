#!/bin/sh
# KMS atomic test steps for sysperf (-m kms) on hamoa-iot-evk:
#   kms_steps (pushed with run.py --push) does A modeset, B 10 nonblocking page
#   flips, C overlay 1:1, D overlay scaled, E plane moves, F overlay off, then
#   exits (Z, fbcon takes the display back). It writes "KMS_STEP <name>
#   begin|end" into trace_marker itself; the kms analyzer splits on them.
M=/sys/kernel/tracing/trace_marker
KMS=${KMS_STEPS:-/sysperf_bin/kms_steps}
sleep 1
$KMS 10
echo "KMS_STEP Z_exit end" > $M
sleep 2
