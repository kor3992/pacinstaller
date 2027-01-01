#!/usr/bin/env python3
"""PacInstaller: a lightweight terminal package browser for Arch Linux."""

from __future__ import annotations

import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import termios
import threading
import time
import tty
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

APP_NAME = "PACINSTALLER"
VERSION = "3.0"

GREEN = "\033[32m"
CYAN = "\033[36m"
WHITE = "\033[37m"
YELLOW = "\033[33m"
RED = "\033[31m"
BOLD = "\033[1m"
DIM = "\033[2m"
RESET = "\033[0m"

MENU_ITEMS = [
    ("Install official package", "Official"),
    ("Install AUR package", "AUR"),
    ("Remove installed package", "Remove"),
    ("Exit", "Exit"),
]

PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._+-]*$")


def run_capture(command: list[str], timeout: Optional[int] = None) -> tuple[int, str, str]:
    try:
        result = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
        return result.returncode, result.stdout, result.stderr
    except FileNotFoundError as exc:
        return 127, "", str(exc)
    except subprocess.TimeoutExpired:
        return 124, "", "Command timed out."


def ensure_yay() -> bool:
    if shutil.which("yay"):
        return True

    print("yay is not installed. PacInstaller will install it first.\n")
    print("Installing the required build tools...\n")

    result = subprocess.run([
        "sudo", "pacman", "-S", "--needed", "--noconfirm", "git", "base-devel"
    ])
    if result.returncode != 0:
        print("\nFailed to install git/base-devel. yay was not installed.")
        return False

    with tempfile.TemporaryDirectory(prefix="pacinstaller-yay-") as temp_dir:
        build_dir = os.path.join(temp_dir, "yay")
        print("\nDownloading yay from the AUR...\n")
        result = subprocess.run([
            "git", "clone", "https://aur.archlinux.org/yay.git", build_dir
        ])
        if result.returncode != 0:
            print("\nFailed to clone the yay AUR repository.")
            return False

        print("\nBuilding and installing yay...\n")
        result = subprocess.run(
            ["makepkg", "-si", "--noconfirm"],
            cwd=build_dir,
        )
        if result.returncode != 0:
            print("\nFailed to build/install yay.")
            return False

    if not shutil.which("yay"):
        print("\nyay is still not available after installation.")
        return False

    print("\nyay installed successfully.")
    time.sleep(1)
    return True


def get_packages(source: str) -> tuple[list[str], str]:
    if source == "AUR":
        command = ["yay", "-Slqa"]
    elif source == "Remove":
        command = ["pacman", "-Qq"]
    else:
        command = ["pacman", "-Slq"]

    code, stdout, stderr = run_capture(command, timeout=120)
    if code != 0:
        return [], (stderr.strip() or f"Command failed with exit code {code}.")

    packages = sorted(set(line.strip() for line in stdout.splitlines() if line.strip()))
    return packages, ""


def get_package_info(package: str, source: str) -> str:
    if source == "Remove":
        command = ["pacman", "-Qi", package]
    elif source == "AUR":
        command = ["yay", "-Si", package]
    else:
        command = ["pacman", "-Si", package]

    code, stdout, stderr = run_capture(command, timeout=15)
    if code == 0 and stdout.strip():
        return stdout.strip()
    return stderr.strip() or "No package information available."


class Terminal:
    """Owns raw terminal mode and restores it before running package managers."""

    def __init__(self) -> None:
        self.fd = sys.stdin.fileno()
        self.old_settings = None
        self.active = False

    def enter(self) -> None:
        if self.active:
            return
        self.old_settings = termios.tcgetattr(self.fd)
        tty.setraw(self.fd)
        self.active = True
        # Alternate screen, hide cursor, and request Kitty keyboard flags:
        # disambiguate + report all keys + report associated text.
        sys.stdout.write("\033[?1049h\033[?25l\033[>25u\033[2J\033[H")
        sys.stdout.flush()

    def leave(self) -> None:
        if not self.active:
            return
        try:
            sys.stdout.write("\033[<u\033[0m\033[?25h\033[?1049l")
            sys.stdout.flush()
        finally:
            if self.old_settings is not None:
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old_settings)
            self.active = False


@dataclass
class KeyEvent:
    kind: str
    value: str = ""


def _read_escape_sequence(fd: int) -> bytes:
    data = bytearray()
    deadline = time.monotonic() + 0.045

    while len(data) < 64:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            break
        chunk = os.read(fd, 1)
        if not chunk:
            break
        data.extend(chunk)
        # CSI/SS3 sequences end in a final byte in the range 0x40-0x7e.
        if len(data) >= 2 and 0x40 <= data[-1] <= 0x7E:
            break
        deadline = time.monotonic() + 0.045

    return bytes(data)


def read_key(timeout: float = 0.1) -> Optional[KeyEvent]:
    fd = sys.stdin.fileno()
    ready, _, _ = select.select([fd], [], [], timeout)
    if not ready:
        return None

    first = os.read(fd, 1)
    if not first:
        return KeyEvent("QUIT")

    if first == b"\x03":
        return KeyEvent("QUIT")
    if first in (b"\r", b"\n"):
        return KeyEvent("ENTER")
    if first in (b"\x7f", b"\x08"):
        return KeyEvent("BACKSPACE")
    if first == b"\x1b":
        sequence = _read_escape_sequence(fd)
        if not sequence:
            return KeyEvent("ESC")
        return parse_escape(sequence)

    # UTF-8 text input; package names are ASCII, but allow normal Unicode input too.
    if first[0] >= 0xC2:
        needed = 1 if first[0] < 0xE0 else 2 if first[0] < 0xF0 else 3
        data = bytearray(first)
        for _ in range(needed):
            ready, _, _ = select.select([fd], [], [], 0.02)
            if not ready:
                break
            data.extend(os.read(fd, 1))
        text = data.decode("utf-8", errors="ignore")
        return KeyEvent("TEXT", text) if text else None

    value = first.decode("ascii", errors="ignore")
    if value and value.isprintable():
        return KeyEvent("TEXT", value)
    return None


def parse_escape(sequence: bytes) -> Optional[KeyEvent]:
    # sequence excludes the initial ESC byte.
    if sequence.startswith(b"["):
        body = sequence[1:].decode("ascii", errors="ignore")

        # Kitty keyboard protocol: CSI key;modifiers;text u
        if body.endswith("u"):
            fields = body[:-1].split(";")
            try:
                code = int(fields[0].split(":", 1)[0])
                modifiers = int(fields[1].split(":", 1)[0]) if len(fields) > 1 and fields[1] else 1
                text_field = fields[2] if len(fields) > 2 else ""

                if code == 13:
                    return KeyEvent("SHIFT_ENTER" if (modifiers - 1) & 1 else "ENTER")
                if code == 27:
                    return KeyEvent("ESC")
                if code in (127, 8):
                    return KeyEvent("BACKSPACE")
                if code == 32 and (modifiers - 1) == 0:
                    return KeyEvent("SPACE")

                if text_field:
                    chars = []
                    for item in text_field.split(":"):
                        if item:
                            try:
                                chars.append(chr(int(item)))
                            except (ValueError, OverflowError):
                                pass
                    if chars:
                        return KeyEvent("TEXT", "".join(chars))

                # Fallback for terminals that send key codes but omit associated text.
                if code >= 32:
                    char = chr(code)
                    if (modifiers - 1) & 1 and char.isalpha():
                        char = char.upper()
                    return KeyEvent("TEXT", char)
            except (ValueError, OverflowError):
                return None

        # Standard CSI navigation sequences.
        if body in ("A", "1A") or body.endswith(";1A"):
            return KeyEvent("UP")
        if body in ("B", "1B") or body.endswith(";1B"):
            return KeyEvent("DOWN")
        if body in ("H", "1H", "1;1H", "7~", "7;1~"):
            return KeyEvent("HOME")
        if body in ("F", "1F", "1;1F", "8~", "8;1~"):
            return KeyEvent("END")
        if body in ("5~", "5;1~"):
            return KeyEvent("PAGEUP")
        if body in ("6~", "6;1~"):
            return KeyEvent("PAGEDOWN")
        if body in ("12~", "1Q", "1;1Q"):
            return KeyEvent("F2")

    elif sequence.startswith(b"O"):
        code = sequence[1:]
        if code == b"A":
            return KeyEvent("UP")
        if code == b"B":
            return KeyEvent("DOWN")
        if code == b"H":
            return KeyEvent("HOME")
        if code == b"F":
            return KeyEvent("END")
        if code == b"Q":
            return KeyEvent("F2")

    return None


class PacInstaller:
    def __init__(self, terminal: Terminal, pool: ThreadPoolExecutor) -> None:
        self.terminal = terminal
        self.pool = pool
        self.page = "Menu"
        self.menu_index = 0
        self.source = "Official"
        self.query = ""
        self.packages: list[str] = []
        self.filtered: list[str] = []
        self.selected: set[str] = set()
        self.package_index = 0
        self.scroll = 0
        self.status = ""
        self.loading_future: Optional[Future] = None
        self.info_future: Optional[Future] = None
        self.info_target = ""
        self.info_text = "Select a package to view details."
        self.info_cache: dict[tuple[str, str], str] = {}
        self.running = True

    def load_packages(self, source: str) -> None:
        self.page = "Packages"
        self.source = source
        self.query = ""
        self.packages = []
        self.filtered = []
        self.selected.clear()
        self.package_index = 0
        self.scroll = 0
        self.status = "Loading package list..."
        self.info_text = "Select a package to view details."
        self.info_future = None
        self.info_target = ""
        self.loading_future = self.pool.submit(get_packages, source)

    def poll_workers(self) -> None:
        if self.loading_future and self.loading_future.done():
            try:
                packages, error = self.loading_future.result()
                self.packages = packages
                self.apply_filter()
                self.status = error or f"Loaded {len(packages):,} packages."
            except Exception as exc:
                self.status = f"Could not load packages: {exc}"
            self.loading_future = None

        if self.info_future and self.info_future.done():
            try:
                self.info_text = self.info_future.result()
            except Exception as exc:
                self.info_text = f"Could not load package information: {exc}"
            self.info_future = None

        if self.page == "Packages" and self.filtered:
            package = self.filtered[self.package_index]
            key = (self.source, package)
            if key in self.info_cache:
                if self.info_target != package:
                    self.info_text = self.info_cache[key]
                    self.info_target = package
                    self.info_future = None
            elif self.info_target != package:
                self.info_target = package
                self.info_text = "Loading package information..."
                self.info_future = self.pool.submit(get_package_info, package, self.source)
                self.info_future.add_done_callback(
                    lambda future, cache_key=key: self._cache_info(cache_key, future)
                )

    def _cache_info(self, key: tuple[str, str], future: Future) -> None:
        try:
            self.info_cache[key] = future.result()
            if len(self.info_cache) > 300:
                self.info_cache.pop(next(iter(self.info_cache)))
        except Exception:
            pass

    def apply_filter(self) -> None:
        query = self.query.casefold()
        if query:
            self.filtered = [name for name in self.packages if query in name.casefold()]
        else:
            self.filtered = self.packages[:]
        self.package_index = 0
        self.scroll = 0
        self.info_target = ""
        self.info_future = None
        self.info_text = "Select a package to view details."

    def visible_rows(self, height: int) -> int:
        return max(1, height - 14)

    def keep_selection_visible(self, height: int) -> None:
        rows = self.visible_rows(height)
        if self.package_index < self.scroll:
            self.scroll = self.package_index
        elif self.package_index >= self.scroll + rows:
            self.scroll = self.package_index - rows + 1
        self.scroll = max(0, self.scroll)

    @staticmethod
    def clip(text: str, width: int) -> str:
        if width <= 0:
            return ""
        return text[:width]

    def render(self) -> None:
        size = shutil.get_terminal_size((100, 30))
        width, height = size.columns, size.lines
        if width < 70 or height < 18:
            sys.stdout.write("\033[H\033[2J")
            sys.stdout.write(f"{APP_NAME} - Terminal window too small\r\n")
            sys.stdout.write("Please use at least 70 columns and 18 rows.\r\n")
            sys.stdout.write(f"Current size: {width}x{height} | Press Q to quit\r\n")
            sys.stdout.flush()
            return

        output = ["\033[H"]
        for row in range(1, height + 1):
            output.append(f"\033[{row};1H\033[2K")

        def put(row: int, col: int, text: str, color: str = "") -> None:
            if row < 1 or row > height or col < 1 or col > width:
                return
            available = width - col + 1
            text = self.clip(text, available)
            output.append(f"\033[{row};{col}H{color}{text}{RESET if color else ''}")

        put(2, 3, APP_NAME, GREEN + BOLD)
        put(3, 3, f"Arch Linux package manager  |  v{VERSION}", CYAN)
        put(5, 3, "─" * (width - 6), DIM)

        if self.page == "Menu":
            put(7, 5, "MAIN MENU", WHITE + BOLD)
            for i, (label, _) in enumerate(MENU_ITEMS):
                row = 10 + i * 2
                marker = "> " if i == self.menu_index else "  "
                color = GREEN + BOLD if i == self.menu_index else WHITE
                put(row, 6, marker + label, color)
            put(height - 3, 3, "UP/DOWN  Navigate     ENTER  Select     Q  Quit", CYAN)
        else:
            title = {
                "Official": "OFFICIAL REPOSITORIES",
                "AUR": "AUR PACKAGES",
                "Remove": "INSTALLED PACKAGES",
            }.get(self.source, "PACKAGES")
            put(7, 3, title, WHITE + BOLD)
            put(8, 3, "Search: " + self.query + "_", CYAN)

            divider = max(42, width // 2)
            put(6, divider, "PACKAGE INFORMATION", WHITE + BOLD)
            put(7, divider, "─" * (width - divider - 2), DIM)

            if self.loading_future:
                put(10, 4, "Loading package list...", YELLOW)
            elif not self.filtered:
                message = "No matching packages. Shift+Enter tries the search text directly."
                put(10, 4, message, YELLOW)
            else:
                rows = self.visible_rows(height)
                for offset, package in enumerate(self.filtered[self.scroll:self.scroll + rows]):
                    index = self.scroll + offset
                    row = 10 + offset
                    selected = package in self.selected
                    marker = "[x] " if selected else "[ ] "
                    pointer = "> " if index == self.package_index else "  "
                    color = GREEN + BOLD if index == self.package_index else WHITE
                    put(row, 3, pointer + marker + package, color)

            if self.info_text:
                info_lines = self.info_text.expandtabs(4).splitlines()
                info_width = width - divider - 5
                max_info_lines = height - 13
                for index, line in enumerate(info_lines[:max_info_lines]):
                    cleaned = line.replace("\x1b", "")
                    put(9 + index, divider, cleaned, WHITE)

            put(height - 4, 3, self.status, YELLOW if self.status else DIM)
            put(height - 3, 3, f"Matches: {len(self.filtered):,}   Selected: {len(self.selected)}", CYAN)
            put(height - 2, 3, "UP/DOWN Move  SPACE Select  ENTER Install/Remove  SHIFT+ENTER Use Search (comma-separated names)  F2 Fallback  ESC Back", CYAN)

        output.append("\033[J\033[?25l")
        sys.stdout.write("".join(output))
        sys.stdout.flush()

    def perform_action(self, names: list[str]) -> None:
        names = list(dict.fromkeys(name.strip() for name in names if name.strip()))
        if not names:
            self.status = "Enter or select at least one package."
            return

        invalid = [name for name in names if not PACKAGE_NAME_RE.fullmatch(name)]
        if invalid:
            self.status = "Invalid package name: " + ", ".join(invalid[:3])
            return

        if self.source == "Remove":
            command = ["sudo", "pacman", "-Rns", "--noconfirm", *names]
            action = "Removing"
        elif self.source == "AUR":
            command = ["yay", "-S", "--needed", "--noconfirm", *names]
            action = "Installing"
        else:
            command = ["sudo", "pacman", "-S", "--needed", "--noconfirm", *names]
            action = "Installing"

        self.terminal.leave()
        try:
            print(f"\n{APP_NAME}: {action} {', '.join(names)}\n")
            result = subprocess.run(command)
            print(f"\nPackage manager exited with status {result.returncode}.")
        except KeyboardInterrupt:
            print("\nPackage operation interrupted.")
        except OSError as exc:
            print(f"\nCould not start package manager: {exc}")
        try:
            input("\nPress Enter to return to PacInstaller...")
        except EOFError:
            self.running = False
            return
        finally:
            if self.running:
                self.terminal.enter()

        if self.running:
            self.selected.clear()
            self.load_packages(self.source)

    def start_current_action(self) -> None:
        if self.selected:
            self.perform_action(sorted(self.selected))
        elif self.filtered:
            self.perform_action([self.filtered[self.package_index]])
        else:
            self.status = "Nothing selected. Use Shift+Enter to try the search text."

    def direct_search_action(self) -> None:
        names = self.query.replace(",", " ").split()
        if not names:
            self.status = "Type a package name first."
            return
        self.perform_action(names)

    def handle_key(self, event: KeyEvent) -> None:
        key = event.kind

        if key == "QUIT":
            self.running = False
            return

        if self.page == "Menu":
            if key == "UP":
                self.menu_index = max(0, self.menu_index - 1)
            elif key == "DOWN":
                self.menu_index = min(len(MENU_ITEMS) - 1, self.menu_index + 1)
            elif key == "ENTER":
                choice = MENU_ITEMS[self.menu_index][1]
                if choice == "Exit":
                    self.running = False
                else:
                    self.load_packages(choice)
            elif key == "TEXT" and event.value.lower() == "q":
                self.running = False
            return

        if key == "ESC":
            self.page = "Menu"
            self.status = ""
            return
        if key == "UP":
            self.package_index = max(0, self.package_index - 1)
        elif key == "DOWN":
            self.package_index = min(max(0, len(self.filtered) - 1), self.package_index + 1)
        elif key == "PAGEUP":
            self.package_index = max(0, self.package_index - 10)
        elif key == "PAGEDOWN":
            self.package_index = min(max(0, len(self.filtered) - 1), self.package_index + 10)
        elif key == "HOME":
            self.package_index = 0
        elif key == "END":
            self.package_index = max(0, len(self.filtered) - 1)
        elif key == "SPACE":
            if self.filtered:
                package = self.filtered[self.package_index]
                if package in self.selected:
                    self.selected.remove(package)
                else:
                    self.selected.add(package)
        elif key == "BACKSPACE":
            self.query = self.query[:-1]
            self.apply_filter()
        elif key == "ENTER":
            self.start_current_action()
        elif key in ("SHIFT_ENTER", "F2"):
            self.direct_search_action()
        elif key == "TEXT":
            if event.value and all(char.isprintable() for char in event.value):
                self.query += event.value
                self.apply_filter()

        self.keep_selection_visible(shutil.get_terminal_size((100, 30)).lines)

    def run(self) -> None:
        self.terminal.enter()
        try:
            while self.running:
                self.poll_workers()
                self.render()
                event = read_key(0.08)
                if event is not None:
                    self.handle_key(event)
        finally:
            self.terminal.leave()


def main() -> int:
    if os.name != "posix" or not sys.stdin.isatty() or not sys.stdout.isatty():
        print("PacInstaller must be run inside a real terminal.")
        return 1

    if os.geteuid() == 0:
        print("Please run PacInstaller as your normal user, not as root.")
        return 1

    if not shutil.which("pacman"):
        print("pacman was not found. This program is intended for Arch Linux.")
        return 1

    if not ensure_yay():
        input("\nPress Enter to exit...")
        return 1

    terminal = Terminal()
    pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="pacinstaller")
    try:
        app = PacInstaller(terminal, pool)
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        terminal.leave()
        pool.shutdown(wait=False, cancel_futures=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
