#!/usr/bin/env python3
"""Temporarily request HIGH compaction and restore the original value."""
import signal
import time

from proactiveness_actuator import ProactivenessActuator


def stop(_signal, _frame):
    raise KeyboardInterrupt


def main():
    signal.signal(signal.SIGTERM, stop)
    actuator = ProactivenessActuator(floor_at_original=True)
    actuator.start()
    try:
        print(actuator.apply_mode("HIGH"), flush=True)
        time.sleep(30)
    except KeyboardInterrupt:
        pass
    finally:
        print("Restoration:", actuator.restore(), flush=True)


if __name__ == "__main__":
    main()
