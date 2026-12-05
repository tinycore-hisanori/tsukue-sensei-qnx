#!/bin/sh
# "Busy Pi" demo: load all 4 cores at the ordinary priority (10), make the teacher talk,
# and print the audio stats face_link logs (max_wait_ms, underruns).
# Run it twice to compare: AUDIO_PRIO=25 (default, real-time voice) and AUDIO_PRIO=0 (no priority)
#   usage: stress_demo.sh [hogs=8] [seconds=20]
N=${1:-8}; SEC=${2:-20}
LOG=/data/tsukue/log/events-$(date +%Y%m%d).jsonl
cd /data/tsukue/app || exit 1
PIDS=""
i=0; while [ $i -lt $N ]; do
  on -p 10r sh -c 'while :; do :; done' & PIDS="$PIDS $!"; i=$((i+1))
done
echo "started $N busy loops at priority 10:$PIDS"
sleep 1
python3 -c "
from common import send, VOICE_PORT
send(VOICE_PORT, 'say', text='いまパイのCPUはぜんぶいそがしいけど、先生の声はとぎれないよ。リアルタイムOSのおかげなんだ。', emo='happy')"
sleep $SEC
kill $PIDS 2>/dev/null
echo "--- audio_stats (newest last) ---"
grep '"audio_stats"' "$LOG" | tail -3
