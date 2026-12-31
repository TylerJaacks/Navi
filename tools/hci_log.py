"""Show a melonDS Bluetooth packet log (MELONDS_BT_LOG) without the save-flash traffic.

    python tools/hci_log.py                      # data/bt_hci.log
    python tools/hci_log.py data/bt_hci.log 5000 # from line 5000 on

Lines starting '>' go from the game to the chip, '<' come back, '#' are notes.
"""
import sys

FLASH = ("ED", "EE", "EC")          # vendor commands FCED/FCEE/FCEC: the save flash


def is_flash(line: str) -> bool:
    b = line.split()
    if b[0] == ">" and b[1] == "01":                    # command
        return b[3] == "FC" and b[2] in FLASH
    if b[0] == "<" and b[1:3] == ["04", "0E"]:          # command complete
        return b[6] == "FC" and b[5] in FLASH
    return False


def main() -> int:
    path = sys.argv[1] if len(sys.argv) > 1 else "data/bt_hci.log"
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    with open(path) as fh:
        lines = fh.read().splitlines()
    shown = 0
    for i, line in enumerate(lines[start:], start):
        if line and (line[0] == "#" or not is_flash(line)):
            print(i, line[:150])
            shown += 1
    print("lines", len(lines), "shown", shown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
