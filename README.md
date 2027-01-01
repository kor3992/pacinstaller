
# pacinstaller

A terminal-based package browser and installer for Arch Linux.

## Features

- Browse official Arch Linux packages.
- Browse AUR packages.
- View package information before installation.
- Search packages while typing.
- Install multiple packages at once.
- Remove installed packages.
- Automatically install `yay` if it is not already available.
- Enter package names manually, even if they are not found in the package list.
- Keyboard-driven terminal interface.

## Requirements

- Arch Linux or an Arch-based distribution
- Python 3
- `pacman`
- `sudo`
- An interactive terminal

Run pacinstaller as a regular user, not as root.

## Installation

Clone the repo and run:

```bash
sudo pacman -S --needed base-devel git
makepkg --printsrcinfo > .SRCINFO
makepkg -si
```

## Usage

Start pacinstaller:

```bash
pacinstaller
```

Use the keyboard to navigate through the menus and package lists.

## Keybindings

### Main menu

| Key | Action |
|---|---|
| Up / Down | Navigate |
| Enter | Select |
| Q | Quit |

### Package browser

| Key | Action |
|---|---|
| Up / Down | Navigate |
| Page Up / Page Down | Scroll |
| Home / End | First / last package |
| Space | Select / deselect package |
| Enter | Install or remove |
| Shift + Enter | Install manually entered package names |
| F2 | Submit search as package names |
| Esc | Back |
| Backspace | Delete search characters |
| Ctrl + C | Exit |

## Package installation

pacinstaller supports both official repository packages and AUR packages.

If `yay` is not installed, pacinstaller attempts to install it automatically.

Package installation and removal use non-interactive confirmation through `--noconfirm`.

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.
