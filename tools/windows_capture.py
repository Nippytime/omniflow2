"""Read-only native window capture smoke test. Never sends mouse or keys."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2
from omniflow.windows_target import WindowsTarget, list_windows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hwnd', type=lambda value: int(value, 0))
    parser.add_argument('--output', type=Path, default=Path('window-capture.png'))
    args = parser.parse_args()
    windows = list_windows()
    if args.hwnd is None:
        for info in windows:
            print(f'{info.hwnd:#x} | PID {info.pid} | {info.title}')
        return
    target = next((info for info in windows if info.hwnd == args.hwnd), None)
    if target is None:
        parser.error('Select a visible, non-minimized window from the list')
    if args.output.exists():
        parser.error('Output already exists; choose a new filename')
    frame = WindowsTarget(target).capture()
    if not cv2.imwrite(str(args.output), frame.pixels):
        raise OSError('Could not save screenshot')
    print(f'Captured {frame.pixels.shape[1]}x{frame.pixels.shape[0]}: {args.output}')


if __name__ == '__main__':
    main()
