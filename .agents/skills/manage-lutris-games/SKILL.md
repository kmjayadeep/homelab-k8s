---
name: manage-lutris-games
description: Install, configure, repair, rename, add artwork to, and uninstall games in the Wolf Lutris app (lutris-gamepad-ui, Wine/Proton through umu) on the homelab. Covers getting ISO or setup.exe media onto the TrueNAS downloads share from NixOS, per-game Wine prefixes, editing Lutris entries (game yml and pga.db), diagnosing games that exit within seconds (Proton logs, missing DLLs, Lutris D3D Extras), cover art from lutris.net/IGDB, and clean uninstalls. Use for any request about games in Lutris on Wolf.
---

# Manage Lutris games on Wolf

## Scope and safety

Resolve paths from the repository root. Read `AGENTS.md` and `clusters/titania/apps/wolf/README.md`. Session mechanics (reaching the container, hidden windows, idle switch-back, resolution) are in [operate-wolf-session](../operate-wolf-session/SKILL.md); its `scripts/wolf-exec` helper is used throughout:

```bash
S=.agents/skills/operate-wolf-session/scripts/wolf-exec   # runs in the WolfLutris container as retro
```

- The Lutris app must be running in Moonlight; the library lives on the `wolf-state` PVC and is only reachable through a session.
- Deleting prefixes, game files, entries or media needs explicit approval after you show what exists and its size. Back up `pga.db` and entry ymls before editing them.
- Do not read or list the contents of disc images or installer archives the user has asked you to leave alone; work with paths they give you.
- Keep commits, docs and skills free of the user's game titles.

## Layout

| Thing | Path in the container |
| --- | --- |
| Gamepad UI and its Lutris wrapper | `/opt/gow/app/`, `/opt/gow/app/resources/app.asar.unpacked/lutris_wrapper.py` |
| Entry config (one per game) | `~/.config/lutris/games/<slug>-<timestamp>.yml` |
| Library database | `~/.local/share/lutris/pga.db`, table `games` (`id, name, slug, runner, directory, configpath, installed, year, ...`) |
| Artwork | `~/.local/share/lutris/coverart/<slug>.jpg`, `banners/<slug>.jpg`, `~/.local/share/icons/hicolor/128x128/apps/lutris_<slug>.png` |
| Lutris runtimes (umu, d3d_extras, dxvk, ...) | `~/.local/share/lutris/runtime/` |
| Proton builds | `~/.local/share/Steam/compatibilitytools.d/GE-Proton*/` |
| Logs | `~/.cache/lutris/lutris.log` (rotated `.1`, `.2`, ... per launch), `~/.cache/protonfixes/protonfixes.log` |
| Prefixes | `~/Games/<game>/` by convention; umu's fallback is `~/Games/umu/umu-default` |
| Media share | `/downloads` = TrueNAS `/mnt/main/downloads` over NFS, read-write as uid 1000 (Wine drive letter varies, often `S:`) |

Wine runs through umu-run and GE-Proton inside pressure-vessel. Inside the prefix the Windows user is `steamuser`. `python3` is available in the container for SQLite edits; there is no `sqlite3` binary.

## 1. Choose the install path

In order of preference:

1. **Steam games:** use the Wolf Steam app, not Lutris.
2. **Store games (GOG, Epic, EA, Ubisoft, itch.io, Humble):** desktop Lutris → Sources → sign in → Install. Lutris creates the prefix and records the install directory.
3. **lutris.net install script:** search the game in desktop Lutris or at lutris.net. Scripts set the runner, DLLs and fixes, and accept local setup files.
4. **Own installer or disc image:** desktop Lutris → **+** → "Install a Windows game from media", or the two-pass method in section 3.

The desktop Lutris window is reachable from the gamepad UI menu. Under Gamescope it opens full screen.

## 2. Get media onto the share

The container cannot loop-mount images (its device cgroup allows only input and DRM devices; there is no `/dev/fuse`). Extract on a workstation into the share, for example from NixOS:

```bash
sudo mkdir -p /mnt/nas-downloads
nix-shell -p nfs-utils --run 'sudo mount.nfs truenas.cosmos.cboxlab.com:/mnt/main/downloads /mnt/nas-downloads'   # add -o nolock if statd is missing
mkdir /mnt/nas-downloads/<game>-disc
nix-shell -p p7zip --run '7z x <image>.iso -o/mnt/nas-downloads/<game>-disc'
# fallback for images 7z cannot read: sudo mount -o loop,ro <image>.iso /mnt/iso && cp -r /mnt/iso/. <dest>/
ls -ln /mnt/nas-downloads/<game>-disc | head          # owner should be uid 1000
sudo umount /mnt/nas-downloads
```

`access denied by server` means the export does not allow the workstation. Multi-disc sets: extract all discs into one folder, later discs overwriting earlier ones.

## 3. Install from setup.exe with "Add Game"

When only the gamepad UI's "Add Game" (manual entry) is available, use two passes:

1. **Pass 1 (installer):** Info → name. Game → executable = the setup exe under `/downloads/...`, Wine prefix = `/home/retro/Games/<game>`, working directory = the setup folder. Leave "integrate system files" off (keeps Documents/saves inside the prefix). Save and launch.
2. In the installer, install to a path on **C:** (inside the prefix, local disk). Never to the share's drive (slow NFS) or `Z:` (the Linux root).
3. **Pass 2 (game):** edit the entry: executable = the installed game exe under `<prefix>/drive_c/...`, working directory = its folder.

**Always verify the prefix was saved.** The form has been seen to drop it, and umu then silently uses the shared `~/Games/umu/umu-default`:

```bash
$S -- sh -c 'cat ~/.config/lutris/games/*.yml'
```

If an install already landed in `umu-default`, either set `prefix:` to that path or (with approval) move it to `~/Games/<game>` and update the entry; Proton prefixes tolerate a rename. One game per prefix keeps uninstalls and DLL overrides independent.

Long installs: keep the Moonlight stream open (idle switch-back kills the installer) and check progress as in operate-wolf-session section 3. Hidden installer windows: section 2 there.

## 4. Edit an entry directly

Entry yml (write via stdin, keep a backup):

```yaml
game:
  exe: /home/retro/Games/<game>/drive_c/<path>/<game>.exe
  prefix: /home/retro/Games/<game>
  working_dir: /home/retro/Games/<game>/drive_c/<path>
wine:
  d3d_extras: false        # see section 5
```

```bash
F='~/.config/lutris/games/<slug>-<ts>.yml'
$S -- sh -c "cp $F $F.bak && cat > $F" < entry.yml
```

Database fields (name, slug, year, `directory`) with a dated backup:

```bash
$S -- sh -c 'cp ~/.local/share/lutris/pga.db ~/.local/share/lutris/pga.db.bak-$(date +%Y%m%d)'
$S -- python3 -c '
import sqlite3, os
c = sqlite3.connect(os.path.expanduser("~/.local/share/lutris/pga.db"))
c.execute("update games set name=?, slug=?, year=?, directory=? where id=?", ("<Name>", "<slug>", <year>, "/home/retro/Games/<game>", <id>))
c.commit()
print(list(c.execute("select id, name, slug, directory, configpath from games")))'
```

- `configpath` is the yml basename without `.yml`; changing the slug does not require renaming the yml.
- Set `directory` to the game's prefix so Lutris's "Remove game files" deletes the right thing; for manually added games it is empty and removal deletes only the entry.

Verify what the gamepad UI will show, then have the user quit and restart Lutris (the UI loads the list at start):

```bash
$S -- python3 /opt/gow/app/resources/app.asar.unpacked/lutris_wrapper.py --list-games 2>/dev/null \
  | grep -o -E '"(name|slug|coverPath)": *("[^"]*"|null)'
```

## 5. A game exits within seconds

Signs: nothing appears, and `lutris.log` ends with `Game still running (state: running)` / `Stopping <slug> (wine)` / `The game has run for a very short time, did it crash?`. Lutris then shuts down and kills what is left. That message is the symptom, not the cause.

1. Launch the game directly with Proton logging to see why it exits:

   ```bash
   P=$($S -- sh -c 'ls -d ~/.local/share/Steam/compatibilitytools.d/GE-Proton* | sort -V | tail -1')
   $S --detach -- sh -c "cd '<game dir>' && WINEPREFIX=<prefix> PROTONPATH=$P GAMEID=umu-default PROTON_LOG=1 PROTON_LOG_DIR=/tmp \
     ~/.local/share/lutris/runtime/umu/umu-run ./<game>.exe > /tmp/run.log 2>&1"
   sleep 60; $S -- sh -c 'ps -eo etime,time,pcpu,args | grep -i "<game>" | grep -v grep'
   ```

2. Search the Proton log (`/tmp/steam-*.log`; the name is derived from `GAMEID`, for example `steam-default.log`) for load failures, skipping the noisy unwind traces:

   ```bash
   $S -- sh -c 'grep -h -v -E "register_module_exception_directory|fixme:" /tmp/steam-*.log \
     | grep -i -E "import_dll|loader_init|c0000135|c0000005|not found|Unhandled" | head -20'
   ```

   - `import_dll Library X.dll ... not found` plus `loader_init ... failed, status c0000135`: a missing DLL.
3. **Missing DirectX helper DLLs (`d3dcompiler_*`, `d3dx9_*`, `d3dx10_*`, `d3dx11_*`):** Lutris's **D3D Extras** (on by default for the Wine runner) replaces Wine's built-ins in the prefix with symlinks into `~/.local/share/lutris/runtime/d3d_extras/`, keeping the originals as `*.dll.orig`. Under Proton these links fail to load. Check with:

   ```bash
   $S -- sh -c 'find <prefix>/drive_c/windows/system32 -maxdepth 1 -type l -lname "*lutris/runtime*" | head'
   ```

   Fix: add `wine: d3d_extras: false` to the entry (or untick D3D Extras in the game's runner options) and launch through Lutris once; Lutris restores the `.orig` files and Proton's built-ins load. Verify the DLL is a regular file afterwards.
4. Only if a DLL is genuinely absent, install it with winetricks through umu: `umu-run winetricks -q <verb>` with the same `WINEPREFIX`, `PROTONPATH` and `GAMEID`. Check the result; it has failed to place files in this setup.
5. If the game runs but nothing is visible, it is a window problem, not a crash (operate-wolf-session section 2).

First launches can sit on a black screen for a minute or two while shaders compile; high CPU on the game process means it is working.

## 6. Name and artwork

The gamepad UI shows the `name` column and the cover at `coverart/<slug>.jpg` (it falls back to service media by slug).

1. Look up the canonical slug and media:

   ```bash
   curl -sSL https://lutris.net/api/games/<slug> | python3 -I -c 'import json,sys; d=json.load(sys.stdin); print({k: d.get(k) for k in ("name","slug","year","coverart","banner_url","icon_url")})'
   ```

2. The `coverart` value is an IGDB `cover_big` URL (264×352). For a sharper cover on 4K clients use the same image id at `https://images.igdb.com/igdb/image/upload/t_cover_big_2x/<id>.jpg` (528×704).
3. Download into the scratchpad, check the files really are JPEG/PNG (magic bytes, dimensions), look at the cover, then copy each in with `$S -- sh -c 'mkdir -p "$(dirname <dest>)" && cat > <dest>' < file`.
4. Update `name`, `slug` and `year` in `pga.db` (section 4) so the slug matches the artwork filenames, verify with `--list-games`, and have the user restart Lutris.

## 7. Uninstall

1. Inventory and show the user what exists and its size: the entry (`pga.db` row, yml), the prefix (`du -sh ~/Games/*`; check nothing else is installed in it, especially `umu-default`), and the source media on `/downloads`.
2. Confirm the processes are gone (`$S -- ps -eo args | grep -i -E 'wineserver|<game>'`).
3. With approval: delete the prefix, the yml and the `pga.db` row (backup first), plus its artwork. Keep source media unless the user says otherwise.
4. Report freed space (`$S -- df -h /home/retro`) and tell the user to restart Lutris so the list refreshes.

Lutris's own "Remove" with "Remove game files" deletes only `directory`; for entries without it (manual adds) it leaves the prefix behind, so check.

## Completion report

State what changed (entry fields, prefix, files, artwork), backups made, what was verified (wrapper listing, process alive for N seconds, DLL regular file), and what the user must do (restart Lutris, keep the stream open, Moonlight settings).
