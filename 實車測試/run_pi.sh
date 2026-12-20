#!/bin/bash
# usage: run_pi.sh <local script> [args...]  -> copies the script to the Pi and runs it with stdin closed
s="$1"; shift
O="-o BatchMode=yes -o ConnectTimeout=8 -o HostName=CAR_IP -o HostKeyAlias=ros-pi"
n=/tmp/run_$(basename "$s")
scp -q $O "$s" ros-pi:$n && ssh $O ros-pi "bash $n $* < /dev/null"
