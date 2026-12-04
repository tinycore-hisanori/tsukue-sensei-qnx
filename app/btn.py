"""btn: send a button command by hand (stand-in for micro:bit / M5Stack).
usage: python3 btn.py next|prev|choice0|choice1|choice2|hint"""
import sys
from common import send, UI_PORT
send(UI_PORT, "button", cmd=sys.argv[1] if len(sys.argv) > 1 else "next", dev="cli")
