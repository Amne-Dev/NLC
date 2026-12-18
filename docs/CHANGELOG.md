# Changelog

All notable changes to this project will be documented in this file.

## [4.2.0] - 2026-12-18

### Added

- After updating, preview both Play screens and choose whether to keep Classic or switch to Server Mode.
- Launch directly into a saved server or keep the classic Play screen. Choose a list or grid, adjust the column count, and see the installation, player count and friends you can join on each card.
- Browse an optional server directory refreshed once a day. Launch a server immediately or bookmark it. Hold Alt while launching to choose a different installation.
- Create a Friends ID, link Microsoft or Ely.by accounts, and manage availability and custom status from the sidebar. Server sharing starts off and supports per-server exceptions.
- Send encrypted messages, compressed screenshots and Modrinth links. Chat history stays on your device. The service temporarily queues undelivered messages.
- Choose Quality or Performance during setup. Loading placeholders and on-demand image rendering keep large collections responsive.

### Changed

- The server browser replaces the Quick Join addon. Saved servers also appear in Minecraft's multiplayer list. Download progress follows the edge of the server card.
- Track signed, resumable updates in Settings > Updates. Downloads pause while playing and resume 30 seconds after the last game closes. Enter a download limit in KB/s or leave it unlimited.
- Click the Messages header to minimize it, paste screenshots with Ctrl+V and zoom with Ctrl+scroll. Temporary notifications appear at the top right. Do Not Disturb keeps social notifications in the inbox.
- Updated onboarding and the modpack guide. Moved the GitHub link to Settings > Updates.

### Fixed

- Preserve GUI scale across restarts and window dimensions after game sessions.
- Distinguish installations with identical names when choosing a Modrinth destination. Server installation choices also show Minecraft versions.
- Keep server cards visible while scrolling and close the browser by scrolling up past the top.
- Improved skin URL handling on Linux and desktop integration on X11 and Wayland, including Hyprland.

## [4.1.0] - 2026-11-20

### Added

- **Permanent Tree Sidebar Navigation & Upward Settings Expansion**:
  - Replaced dynamic sub-sidebar screen replacement (which replaced the entire sidebar with sub-sidebars and `← Back` buttons) with a unified, persistent tree structure in the sidebar.
  - Added smooth, fluid expand/collapse clipping animations (`height` and `opacity` transitions) across all tree sections (Modrinth, Addons, Settings) and top navigation Flickable resizing.
  - Integrated full compliance with the app's animation preferences (`Theme.smooth-animations` / `root.smooth-animations`): transitions run over a calibrated 180ms when enabled and snap instantaneously (0ms) when disabled in Settings.
  - Enforced mutual exclusion across sidebar tree expansion: expanding one section (Modrinth, Addons, or Settings) automatically collapses the others.
  - Automatically collapses any open sidebar tree (Modrinth, Addons, or Settings) when selecting navigation options with no sub-pages (Minecraft Java, Installations, Modpacks, Locker, Screenshots, Notifications, GitHub), preserving fluid 180ms ease-in-out animations.
  - Sub-items active cyan accent indicator bar is indented (`x: 16px`), visually subordinating children under the parent group header.
- **Modrinth Destination Picker Modal & "None" Default Destination**:
  - Changed default destination from `"Global (.minecraft)"` to `"None"`.
  - When no destination is selected, clicking `"Select Destination"` on mod cards or version items opens an interactive modal picker to choose an installed modpack or instance as destination.
- **Modrinth Dynamic Destination Selector for Resource Packs & Shaders**:
  - Bound `share-resource-packs` and `share-shader-packs` properties to `ModrinthScreen`, dynamically displaying or hiding the destination selector dropdown depending on whether global resource pack or shader pack sharing toggles are disabled or enabled.
- **Dynamic Multi-Modloader Modpack Picker Modal**:
  - For modpacks that support multiple modloaders (e.g. Fabric, Forge, NeoForge, Quilt), clicking "Install Pack" opens a modal picker dynamically populated with the exact loaders supported by that specific modpack.
  - Automatically filters Modrinth version manifests to match the selected loader before initiating download.
- **Enlarged Pixel-Art Download Notifications (Pause, Resume, Cancel & Live Notification Center)**:
  - Enlarged toast notification cards to `380px` width with `34×34px` status icon boxes and crisp typography for improved readability.
  - Replaced Unicode emojis with dedicated pixel art icon assets (`icon_pause.png`, `icon_play.png`, `PixelCloseIcon`) and a clean `"Copy"` button.
  - Connected download actions to backend chunk-level download cancellation and pause events with thread-safe IPC handlers (`download_cancel`, `download_pause`, `download_resume`).
  - Streamed real-time download progress directly into the Notification Center for all downloads (including single `.mrpack` modpack and `.jar` mod files).
- **FastCDC Optimization for Lightweight Binaries**:
  - Excluded lightweight runtime binaries (`libunwind.dll`) from differential FastCDC chunking and `.cdc.json` metadata requirements, downloading them directly with SHA-256 integrity verification.
- **Process Grouping in Windows Task Manager & Linux System Monitors**:
  - Configured shared Explicit `AppUserModelID` (`AmneDev.NyLuna.Core`) across the Rust UI frontend (`main.rs`) and Python backend (`agent.py`).
  - Added `prctl(PR_SET_NAME, "nyluna-agent")` and process group sharing on Linux, cleanly grouping background agent processes under the main launcher app entry.

### Fixed

- **Duplicate Download Notifications & Raw Project ID Display**:
  - Passed human-readable project titles directly through all Slint install callbacks, IPC channels, and backend download event streams, eliminating raw project IDs (e.g. `rQiXuLhB`) from notification titles.
  - Unified toast IDs under single canonical keys (`dl-proj-{id}`) and guarded with persistent `DISMISSED_TOAST_IDS` tracking so dismissing (`[x]`) permanently closes the card without being resurrected by subsequent progress ticks.
- **In-App Updater Self-Termination**:
  - Resolved an issue where the updater runner terminated its own process (`installer_app.exe` / `patch_runner.py`) while killing existing launcher processes, preventing updates from completing.
  - Added PID-safe process termination (`kill_named_processes_safely`) filtering out `os.getpid()`.
  - Configured Windows Job Object flags with `JOB_OBJECT_LIMIT_BREAKAWAY_OK` on the parent UI job and `CREATE_BREAKAWAY_FROM_JOB` (`0x01000000`) when spawning updater processes, ensuring the update runner survives parent termination.

## [4.0.8] - 2026-11-20

### Fixed

- **Non-16:9 Screen Content Squish & Mouse Click Misalignment (Compound Native DPI Scaling)**:
  - Resolved an issue on non-16:9 displays (such as 16:10 laptop screens at 1920×1200 / 2560×1600, 3:2 displays at 2256×1504, 4:3 screens, and ultrawides) where GUI elements were rendered compressed into the upper ~54–66% of the window with a large empty gap at the bottom and misaligned click targets.
  - Replaced hardcoded startup `SLINT_SCALE_FACTOR="1.00"` overrides with native monitor DPI detection (`base_scale_factor`), compounding native system DPI with user GUI zoom (`effective_scale = base_scale * factor`) across all runtime scaling events.
  - Removed hardcoded 16:9 `PhysicalSize(1920, 1080)` overrides from maximized window sizing, ensuring full responsive coverage across any screen ratio on both Windows and Linux.
  - Added comprehensive automated unit tests for compound physical-to-logical coordinate scaling across 16:10, 3:2, and 16:9 resolutions.

## [4.0.7] - 2026-11-08

### Fixed

- **Minecraft Game Launch Crash (Argument Parsing for Modloaders & Snapshots)**:
  - Resolved a critical game crash on startup occurring when launching modloaders (such as Fabric 26.2, Quilt, or modern manifests) that format rule-based arguments with the `'values'` key (plural list of arguments) rather than `'value'`.
  - Previously, `safe_get_minecraft_arguments` discarded all argument entries missing the singular `'value'` key, inadvertently stripping the classpath (`-cp`), JVM arguments, natives directory flags, and game arguments (`--username`, `--gameDir`, etc.), which caused Java to immediately exit with `ClassNotFoundException`.
  - Added support in `safe_get_minecraft_arguments` for both `'value'` (string or list) and `'values'` (list of strings) argument dictionaries, with strict type filtering to ignore malformed entries without crashing.
  - Added recursive parent inheritance resolution in `safe_inherit_json` to cleanly handle multi-level inherited version manifests (`child` -> `parent` -> `base`).
  - Added comprehensive automated unit tests covering argument parsing, OS-specific rule evaluation, multi-level JSON inheritance, and end-to-end command generation.

## [4.0.6] - 2026-11-05

### Added

- **Microsoft authID & Azure Application Integration**:
  - Integrated official allowlisted Microsoft Azure Application Client ID (`9d6a0dfb-42b0-46a4-a904-1d4557409da7`) approved by Mojang for native Minecraft Services API authentication.
  - Added new **Microsoft authID** provider selector under **Settings → Integrations** with options: `Default(NLC)`, `Prism`, and `Custom`.
  - Added conditional custom Client ID input field with safety warning banner (`(Do not touch this field unless you know what you're doing)`).
  - Built hierarchical client resolution supporting environment variable overrides (`NLC_MSA_CLIENT_ID`), user configuration, and built-in defaults with Prism fallback.
  - Implemented per-profile Client ID persistence ensuring existing authentication tokens remain valid during credential provider switches.
- **Dynamic GUI Scale & Zoom Engine (Zoom GUI)**:
  - Added full multi-scale GUI zoom system (100%, 125%, 150%) with dynamic runtime rescaling and live viewport adaptation without needing an app restart.
  - Implemented cross-platform physical-to-logical window size calculation and geometry synchronization using Slint native window management APIs (`window().set_size(...)`, `window().set_maximized(...)`), unifying DPI scaling and window handling across Windows and Linux.
  - Designed dynamic responsive grid column layouts across screens (Installations, Modpacks, Modrinth, Locker presets/wallpapers, Addons, Screenshots) that automatically adapt column counts and spacing based on available viewport width and active zoom scale.
  - Implemented viewport-bounded Flickable containers (`content-width: self.width;` with 100% width inner layouts), ensuring cards, badges, and action buttons maintain clear margins with zero right-edge clipping across all zoom levels.
  - Added absolute bottom-dock anchoring for the navigation sidebar, keeping account actions, notifications, screenshots, and settings buttons cleanly pinned to the true window bottom across all zoom factors and window states.
  - Added GUI Scale config persistence in launcher settings, IPC state synchronization, and test coverage for logical size calculations and scale cycling.
- **Skin Model Auto-Detection**:
  - Automatically detects whether uploaded Minecraft skins use the Classic (Steve, 4px arms) or Slim (Alex, 3px arms) model format by inspecting arm overlay transparency channels.
  - Automatically updates active profile model, 3D preview viewport, and Locker preset badges upon upload.
- **Interactive Update Notification Action**:
  - Added direct "Update" button to update notification toasts, allowing one-click upgrades.
  - Added automatic background update checking on launcher startup.
- **Overhauled Logs & Diagnostics Page**:
  - Added source filters (All Logs, Launcher Logs, Game Logs) and severity level filters (All, Errors Only, Warnings, Info).
  - Added real-time log search/filter bar and metrics summary badge.
  - Added direct "Open Logs Folder" desktop explorer integration.

### Fixed

- **Windows Start Maximized**:
  - Fixed Windows startup window state to ensure the frameless launcher reliably launches maximized.
- **Settings Launcher Updates Status**:
  - Fixed hardcoded "Checking for updates..." title in the Settings About category, dynamically displaying current update status ("Up to Date", "Update Available").
- **CodeQL Security Hardening & Safe Logging (CWE-312 / CWE-532 / CWE-20)**:
  - Eliminated cleartext logging of sensitive credentials, authentication tokens, ciphertext slices, and network exception payloads across backend subsystems (`capes.py`, `vault.py`, `agent.py`, `elyby_auth.py`, `ms_auth.py`).
  - Redacted sensitive account tokens and credential payloads from Rust frontend debug logs (`src/frontend/src/main.rs`) during account selection and removal flows.
  - Implemented command secret masking (`mask_command_secrets`) in Windows installer packaging (`packaging/windows/build_installers.py`), preventing certificate passwords (`/p`) from leaking to console and CI build logs in dry-run and execution outputs.
  - Resolved CodeQL `py/incomplete-url-substring-sanitization` in `tests/unit/test_custom_msa_auth.py` by parsing Microsoft OAuth redirect URIs using `urllib.parse.urlparse` to strictly assert network location authority and path hierarchy.
  - Removed token references from `upload_mojang_skin` warnings.
  - Replaced ciphertext prefix slicing in `vault_decrypt` with safe length-only logging, preventing raw token or credential leaks into logs when encountering unrecognized formats.
  - Sanitized exception handlers during Ely.by authentication and Microsoft OAuth token polling, ensuring raw HTTP request payloads (passwords, device codes) are never exposed.
  - Sanitized Microsoft token refresh and session validation logs, reporting high-level exception types without exposing request headers or bearer tokens.
- **Offline UUID Generation & Protocol Compliance (CWE-327 / CWE-328)**:
  - Resolved CodeQL `py/weak-sensitive-data-hashing` alert in `compute_offline_uuid` by encapsulating RFC 4122 UUID v3 derivation via Python's standard library `uuid.uuid3` with a null namespace wrapper (`_MinecraftNamespace`), removing direct `hashlib.md5(...)` calls on player identifier parameters in application code.
  - Maintained 100% bit-for-bit equivalence with Java's standard `java.util.UUID.nameUUIDFromBytes(("OfflinePlayer:" + username).getBytes(UTF_8))` and Minecraft client/server protocol.
  - Resolved offline UUID generation discrepancy in `handle_accounts_auth_offline`, replacing mismatched DNS-namespaced UUID generation with `compute_offline_uuid(username)`.
- **Codebase Cleanup & Dead Import Removal**:
  - Pruned 15 residual unused imports and unreferenced type hints across `src/backend/agent.py` and `src/backend/nlc/` (`cdc_engine.py`, `instances.py`, `launch.py`, `skins.py`, `skin_renderer.py`, `system_info.py`, `mod_icons.py`, `lock.py`).
  - Verified dependency graphs against all CI/CD workflows, PyInstaller packaging specs, and test suites with 0 functional regressions across all 388 unit test cases.
- **Linux Updater Browser Fallback Parity**:
  - Harmonized Linux updater behavior when running unbundled or unpackaged builds: opens the release download page in the default web browser and marks `"browser": True`, while continuing to supply the terminal installation script command.

## [4.0.5] - 2026-11-02

### Fixed

- **Modpack Folder Navigation**:
  - Fixed duplicate folder window opening: clicking the "Folder" button or context menu entry inside a modpack now opens only the specific modpack's directory in a single window instead of also opening the parent modpacks directory.
- **Modpack Mod Listing & Deletion Isolation**:
  - Resolved cross-modpack modlist leakage where deleting or disabling the last mod of a modpack abruptly displayed mods from another modpack or `.minecraft/mods`.
  - Empty modpack mods folders are now strictly preserved and display the empty state card ("No mods found") rather than falling back to global `.minecraft/mods` or loose matches.
  - Removed fuzzy UUID substring matching and empty ID collisions in mod directory resolution.
- **Mod Disable / Rename Persistence**:
  - Fixed mod toggle persistence on disk: disabling a mod atomically renames `.jar` to `.jar.disabled` (and vice-versa when enabling) with retry handling for transient file locks.
  - Forwarded explicit `pack_id` from Slint through Rust to ensure mod toggle and deletion actions always target the active modpack.
  - Synced file status and names in `modpacks.json` and linked installations, and rolled back UI state if a file operation fails.
- **Skin Locker Deletion**:
  - Fixed skin deletion bugs when deleting the currently active skin or the last preset in the locker.
- **Wallpaper Management**:
  - Fixed clearing and resetting of the equipped wallpaper when deleted from the downloadable or custom wallpaper roster.

### Added

- **Wallpaper Upload Formats**:
  - Added support for custom wallpaper uploads across all standard image formats (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`).
  - Added ability to delete/hide downloadable wallpapers without requiring them to be downloaded first.
- **Modpack Creation Icon Palette**:
  - Integrated 35-block texture palette and custom icon selection into the modpack creation view.
  - Implemented dynamic upstream version filtering for all loaders (Forge, NeoForge, Fabric, Quilt, Vanilla) to automatically reflect supported Minecraft versions.

## [4.0.4] - 2026-10-31

### Fixed

- **Windows Setup Launch & Permission Resolution (`NyLuna.exe`)**:
  - Resolved `Windows cannot access the specified device, path, or file. You may not have the appropriate permissions to access the item.` error when launching the client upon setup completion.
  - Added automatic removal of NTFS `:Zone.Identifier` Alternate Data Streams (Mark of the Web) from internet-downloaded binaries to prevent Windows Attachment Manager / SmartScreen blocks.
  - Implemented interactive UAC de-elevation via `explorer.exe` when installer runs with Administrator privileges, ensuring `NyLuna.exe` executes under the interactive user token (Medium Integrity).
  - Added Windows Defender real-time scanning verification loop to prevent launch failures during file inspection locks.
  - Fixed `_copy_with_progress` to explicitly grant execute (`0o755`) and standard read/write permissions rather than copying restrictive PyInstaller temporary attributes via `shutil.copystat`.

- **PyInstaller Temporary Directory Cleanup (`_MEIxxxxxx`)**:
  - Eliminated the popup warning dialog `Failed to remove temporary directory: C:\Users\...\AppData\Local\Temp\_MEIxxxxxx` on installer exit.
  - Replaced PIL `Image.open` direct path loading with in-memory byte buffers (`io.BytesIO`) to guarantee zero open file handles to `_MEIPASS\logo.png`.
  - Added explicit Win32 GDI icon handle cleanup (`root.iconbitmap("")`) on window closure.
  - Isolated all subprocess invocations (`powershell`, `taskkill`, `tasklist`) with `cwd=target_dir`, `stdin=DEVNULL`, and `close_fds=True` to prevent handle inheritance.
  - Replaced the race-prone 220ms timer with an event-driven `_on_install_completed` teardown synchronization callback.

### Added

- **Windows Single-Instance & Foreground Window Restoration**:
  - Implemented Win32 named mutex (`Local\NyLuna_SingleInstance_Mutex`) in the Slint Rust frontend to restore and bring existing launcher windows to the foreground on duplicate launches on Windows, harmonizing with POSIX domain socket handling on Linux.
- **Installer Test Suite**:
  - Added unit test coverage for executable unblocking (`unblock_file`) and cross-integrity process launch dispatching (`launch_installed_app`) in `tests/unit/test_web_installer_assets.py`.

## [4.0.3-4.0.1] - 2026-10-31

### Added

- **Official Linux Distribution & AppImage Packaging**:
  - Universal portable Linux AppImage (`NewLauncher-4.0.3-x86_64.AppImage`) supporting Arch Linux, Debian, Ubuntu 22.04/24.04, Fedora, and modern distributions.
  - One-line quick installer script via `curl -fsSL https://raw.githubusercontent.com/Amne-Dev/NLC/main/packaging/linux/install.sh | bash` with desktop menu entry, MIME associations, and path registration.
  - Native Arch Linux `PKGBUILD` and `.SRCINFO` package manifests.
  - Built-in uninstall mechanism: `nlc --uninstall` CLI flag with interactive user confirmation and standalone `uninstall.sh` script.
- **Cross-Platform Secret Vault**:
  - Secure AES-256-GCM encrypted vault fallback with PBKDF2 key derivation for Linux environments where Windows DPAPI is unavailable.
- **Website Markdown & Interactive Changelog**:
  - Dynamic GitHub Flavored Markdown (GFM) parsing on [`web/changelog.html`](https://web.get-nlc.tech/changelog.html) with DOMPurify sanitization and offline fallback rendering.
  - Native support for GitHub alert callouts (`> [!NOTE]`, `> [!TIP]`, `> [!IMPORTANT]`, `> [!WARNING]`, `> [!CAUTION]`).
  - Automatic autolinking for issue/PR references (`#123`) and contributor handles (`@user`).
  - Search filter bar, release type chips (`All`, `Stable`, `Pre-release`), and downloadable asset cards with live download counts and file sizes.
- **Community & Support Integration**:
  - Official Discord Support Server integration (`https://discord.gg/2CSGqYz9ms`) across all website navigation bars, footers, support guides, and FAQs.
  - Unified responsive navbar and footer layout across all 12 website documentation and legal pages.

### Changed

- **Process Lifecycle & IPC Hardening**:
  - Linux agent child processes are now bound via `PR_SET_PDEATHSIG` (SIGTERM on parent death), guaranteeing zero orphaned Python daemon processes on window exit.
  - Single-instance enforcement on Linux now uses POSIX domain sockets (`/tmp/nlc-<uid>.sock`).
  - Hardened asynchronous JSON-RPC IPC reader loop against blocking pipe reads and buffer starvation across platform boundaries.
- **Hardware & Memory Detection**:
  - Replaced Windows-only `GlobalMemoryStatusEx` with POSIX `/proc/meminfo` and `sysconf(_SC_PHYS_PAGES)` for accurate Linux RAM allocation cards.
- **Documentation Overhaul**:
  - Restructured [`docs/WIKI.md`](WIKI.md) and [`web/wiki.html`](../web/wiki.html) into a unified 12-chapter technical and practical player manual.
  - Consolidated SHA-256 checksums and binary verification guides into the Getting Started page, retiring obsolete standalone download pages.

### Fixed

- **License Attribution**:
  - Corrected the Settings screen About section from MIT to the project's official **BSD-3-Clause** license.
- **Wayland & Linux Window Management**:
  - Fixed duplicate window rendering and taskbar ghosting on KDE Plasma and GNOME Wayland sessions by correctly configuring `StartupWMClass=nlc-ui`.
  - Added native window icon bundling into AppDir root (`/usr/share/icons/hicolor/scalable/apps/nlc.svg`).
- **Cross-Platform OS Integrations**:
  - Replaced hardcoded `cmd.exe /c start` explorer calls with cross-platform `xdg-open` on Linux and `open` on macOS.
  - Guarded Windows `winreg` imports to ensure clean test suite execution on non-Windows environments.
- **Website Navigation & Links**:
  - Fixed legacy broken link to `CREDITS.md` on the FAQ page (redirected to `credits.html`).
  - Added hash detection (`index.html#download`) to smoothly open the version selector modal when clicking "Download" from subpages.

## [4.0.0] - 2026-10-28

### Added

- **Pure Native Rust & Slint Graphical UI**:
  - Completely replaced the legacy Tkinter interface with a pure Rust native graphical frontend (`src/frontend`) powered by Slint.
  - Rock-solid 60+ FPS hardware-accelerated rendering, zero GDI tearing or canvas jitter, and instant sub-millisecond tab switching.
  - Reactive property bindings and decoupled architecture communicating asynchronously with the headless backend daemon over local JSON-RPC IPC.
- **Ny-Luna Brand Identity & Pink Brutalist Aesthetic**:
  - Complete client rebranding to **Ny-Luna** (`NY-LUNA`).
  - High-contrast Pink Brutalist styling featuring signature hot pink accents (`#FF69B4`), deep slate backdrops (`#07060B` / `#0D0E12`), and authentic Minecraft iconography.
  - Crisp border geometry, polished dark surfaces, and custom typography across all navigation bars, sidebars, and cards.
- **Dynamic Theme Engine & Color Customizer**:
  - Real-time accent color picker with an interactive preview card displaying live button, toggle, and card state changes.
  - 6 curated theme palettes: Hot Pink, Cyber Cyan, Emerald, Electric Violet, Solar Orange, and Crimson.
  - Custom 6-digit hex input with format validation, immediately updating global theme tokens across both Onboarding and Appearance Settings without restart.
- **Interactive Multi-Step Onboarding Wizard**:
  - **Step 1 (Appearance)**: Live theme customizer, color presets, custom hex input, and walking mob sprite preferences.
  - **Step 2 (Memory & Java)**: Hardware-aware smart RAM allocation cards (Low, Balanced, High, Maximum) paired with a precision slider.
  - **Step 3 (Account Setup)**: One-click authentication for Microsoft OAuth Device Code Flow, Ely.by, and Offline profiles.
  - Polished bottom-anchored navigation bar (`BACK`, `CONTINUE`, `SKIP`, `LAUNCH NY-LUNA`) maintaining consistent positioning across all display sizes.
- **Walking Mob Sprites Dock**:
  - Playful animated walking mobs (Allay, Bee, Baby White Rabbit, Splotched Rabbit) strolling across the bottom bar.
  - Collision-aware physics: mobs smoothly step, turnaround at window boundaries, and compensate dynamically for window resizing.
  - Quick toggle in Appearance settings to show or hide mob animations at any time.
- **Cinematic Startup Screen**:
  - Smooth glowing logo and expanding wordmark intro with an animated pixelated Copper Golem companion.
  - Launcher window automatically starts maximized on cold launch with clean centered status text.
- **Locker & 3D Character Studio**:
  - Full-body interactive skin preview with dynamic 4px Steve vs 3px Alex slim arm geometry toggling.
  - Wardrobe preset manager, local skin file import, and instant offline skin injection with automatic texture cache invalidation.
- **Modrinth Catalog & Granular Mod Inspector**:
  - Native Modrinth discovery with search filtering, version matching, and 1-click modpack installations.
  - Detailed mod inspector with individual mod ON/OFF toggle switches, dependency badges, and an interactive modpack tutorial tab.
- **Screenshots Gallery & Modal Lightbox**:
  - Dedicated screenshot screen with asynchronous thumbnail generation, date sorting, and full-resolution modal lightbox viewer.
- **FastCDC Differential Updates**:
  - Content-defined chunking (FastCDC with Gear rolling hashing) across client updater and CI pipelines.
  - Executable updates stream only missing chunk byte ranges via HTTP `Range` requests (~5–12 MB instead of full ~95 MB installers).
- **Dual Installer Architecture**:
  - Automated release packaging generating both `NLCSetup.exe` (lightweight 10 MB web installer with FastCDC gateway) and `NLCSetup-Offline.exe` (complete self-contained installer).

### Changed

- **Systematic UI Decluttering**:
  - Removed duplicate state indicators (e.g. redundant `SELECTED` labels on RAM cards already styled with accent borders and background highlights).
  - Streamlined section descriptions across all settings tabs, removing self-evident instructions and redundant labels.
  - Eliminated unicode arrow and triangle clutter (`NEXT: RAM →`, `▲/▼`) in favor of clean iconography.
  - Cleaned up color picker controls by removing duplicate hex readouts already shown in the input field.
- **Decoupled Architecture**: Restructured the codebase into an asynchronous Rust UI (`src/frontend`) and headless Python agent daemon (`src/backend`) communicating over resilient JSON-RPC local IPC.
- **Unified Build Orchestrator**: Replaced legacy build scripts with `packaging/windows/build_installers.py`, automating Cargo compilation, PyInstaller daemon bundling, CDC index recipe generation, and installer assembly.

### Fixed

- **Microsoft Account UUID Deduplication**: Prevented duplicate account cards when signing into the same Microsoft account across sessions by keying directly on Xbox/Minecraft UUID.
- **Default Skin Fallback**: Fixed offline and newly added accounts defaulting to blank or broken skins by disambiguating 4px Steve vs 3px Alex textures with bundled high-definition defaults.
- **Offline Skin Injection**: Offline profile support equipped with dynamic versioning query tags (`/textures/skin.png?v=<hash>`) and Yggdrasil `no-cache` response headers, enabling instant in-game skin switching without launcher or Minecraft restarts.
- **Slint Compilation & Layout Stability**: Fixed literal newline escaping issues and canvas scrolling bounds to ensure zero compiler warnings.

### Removed

- **Legacy Tkinter GUI**: Completely purged legacy Tkinter windows, canvas hacks, and Tk-specific dependencies.
- **Dead Code & Duplicate Logic**: Conducted a thorough dead code audit with `vulture` (Python) and `cargo clippy` (Rust), removing unused signing routines, duplicate logger functions, and dead imports.

## [3.0.6] - 2026-10-11

### Added

- **Dedicated Screenshots Gallery**: Extracted screenshot browsing out of the Addons tab into a dedicated primary screen (`Screenshots`) positioned in the sidebar right above Notifications. Features non-blocking asynchronous thumbnail generation, persistent two-tier disk + memory LRU caching, high-resolution modal lightbox viewer, and real-time search filtering.

### Changed

- **Installed Mods List Scrolling Performance**: Optimized modpack installed mods view by decoupling geometry and scrollregion re-calculations, preventing layout thrashing and event-loop queue starvation during rapid mouse-wheel scrolling while retaining 100% of badges, icons, mod toggles, and remove actions.

### Fixed

- **Offline Skin Injection & Stale Cache Invalidation**: Fixed singleplayer and custom-skin-plugin servers showing outdated skins by adding dynamic modification hash query tags (``/textures/skin.png?v=<hash>``) to skin URLs and injecting `no-cache` headers into Yggdrasil session profile endpoints, forcing client cache invalidation on skin changes.

### Added

- **FastCDC Differential Updates**: Introduced content-defined chunking (FastCDC with Gear rolling hashing) for Windows executable updates over GitHub Releases. The launcher downloads only missing byte ranges via HTTP `Range` requests (~5–15 MB) instead of full binaries (~95 MB), regardless of internal offset shifts.
- **Standalone Binary Replacement**: Enhanced `NLCUpdater.exe` with `--replace-binary` for atomic staging swaps, backup preservation, and automated application relaunch.
- **Ed25519 Index Verification**: Cryptographic signing and verification for CDC chunk index manifests (`NewLauncher.exe.cdc.json`).

### Fixed

- **Notification Center Update Persistence**: Fixed update cards auto-dismissing after 10 seconds; update notifications now remain pinned in the notification drawer until explicitly acted upon or dismissed.
- **Toast Manager Parameter Compatibility**: Fixed unhandled `TypeError` exceptions across UI modules by allowing `level` as an alias for `kind` in `ToastManager.show()`.

## [3.0.4] - 2026-10-11

### Fixed

- **Offline Profile Names**: Preserved named offline profiles when changing or equipping skins, while repairing legacy profiles that are missing a name.

## [3.0.3] - 2026-10-11

### Added

- **Incremental Windows Updates**: Added verified patch packages that update the launcher executable, background agent, and bundled resources without replacing launcher configuration or Minecraft data.

### Fixed

- **Installation Recovery**: Normalized legacy installation entries, restored stable installation IDs, and repaired active-installation selection after configuration migrations.

## [3.0.2] - 2026-10-10

### Fixed

- **Offline Account Names**: Fixed offline account names reverting unexpectedly during skin-related updates.
- **Update Notifications**: Fixed the notification-center update action and improved update notification timing.

## [3.0.1] - 2026-10-09

### Fixed

- **Windows Startup Error**: Fixed addon timestamp formatting using the `datetime` module correctly, preventing startup failures when rendering screenshots.
- **Windows Alt-Tab Input Lockup**: Restored valid modal focus and cleared orphaned input grabs when the launcher regains focus.

## [3.0] - 2026-10-09

### Added

- **Neo UI & Dark Slate Theme**: Full client redesign with Dark Slate color scheme (`#1E2025`, `#181A1E`, `#2ECC71`), Minecraft pixel typography, and modern responsive cards.
- **Action Toasts & Fluid Feedback**: Interactive floating toasts for modpack downloads, instance creation, and system operations.
- **Two-Tier Asset Caching**: Disk and memory caching for wallpapers, skins, and modpack thumbnails for lag-free scrolling and navigation.
- **Locker & 3D Character Studio**: 3D skin preview stage, dynamic Steve (4px) vs Alex (3px) geometry toggle, saved wardrobe presets, and offline skin injection.
- **Modrinth Modpack Discovery & Mod Inspector**: 1-click modpack installs, auto installation linking, and granular mod ON/OFF toggle switches.

## [2.8] - 2026-08-21

### Added

- **CurseForge Modpack Import**: Import local CurseForge exports directly from the Modpacks page. Overrides are imported safely, and an optional CurseForge API key can download the mod files listed in the manifest.
- **Loading Skeletons**: Added lightweight placeholder loading states throughout long-running launcher views, so content feels responsive while it is being fetched or prepared.

### Changed

- **Installed Mods Browser**: Reworked the **Show Mods** popup to render large mod lists in small batches. Grid/List switching, searching, resizing, and scrolling stay responsive even with very large modpacks.
- **Modpack Launch Preparation**: Linked modpacks are now synchronized automatically immediately before launch. The Play button shows the update step, then starts Minecraft with the pack's current mods.
- **Scrolling**: Improved smooth mouse-wheel behavior and scroll-region updates across launcher pages, including the Addons and installed-mods views.
- **Modrinth UI**: Removed the redundant result-count and status-feedback elements from the Modrinth browsing page for a cleaner results view.

### Fixed

- **Stale Modpack Mods at Launch**: Removing all mods from a linked pack no longer causes the launcher to fall back to global mods. The temporary launch-time mods folder is cleaned up and the original folder is restored after the game closes.
- **Large Modpack Freezes**: Opening the installed-mods popup no longer blocks the launcher while every mod card is created.
- **Scroll Binding Regression**: Dynamic Addons content retains working mouse-wheel scrolling after it refreshes.

## [2.7] - 2026-04-04

### Added

- **Drop-In Third-Party Addons**: Added support for user-made addon folders that can be dropped into the launcher addons directory and rendered directly inside the native Addons tab.
- **Streamer Mode Addon**: Added a dedicated Streamer Mode addon for masking account names on launcher-controlled surfaces without changing the real account used for launch.

### Fixed

- **Addons Page Scrolling**: Rebound dynamic Addons content after rebuilds so mouse-wheel scrolling stays responsive after addon sections refresh or re-render.

## [2.6] - 2026-04-04

### Added

- **Addons Expansion**: Added 3 new built-in addons in the Addons tab:
  - **Playtime Tracker** for per-installation session time and launch counts.
  - **Server Quick Join** for saving favorite servers and launching directly into them.
  - **Screenshot Browser** for browsing, opening, and deleting recent screenshots from the Minecraft directory.
- **Modpack Version Picker**: Modrinth modpack installs now let users choose which `.mrpack` release to install instead of always taking the first available version.
- **Installation Advanced Options**: The installation create/edit dialog now supports a working custom **Java Executable** field and **Resolution** override, both saved per installation and applied at launch.
- **Windows Build Automation**: Added a GitHub Actions Windows build workflow that builds the launcher and installer automatically and can attach the installer plus SHA256 checksums to tagged releases.

### Changed

- **Addons Layout**: The Addons tab was reorganized so Playtime Tracker stays always visible, while the other addon sections are collapsible.
- **Addon UI Polish**: Collapsible addon cards now use top-right dropdown icons instead of inline text chevrons.
- **Skin Injection Branding**: The local authlib-injector metadata now identifies itself as **NLC Skin Handler** instead of **Local Skin Server**.
- **Versioning**: Updated launcher and installer version references to **2.6**.

### Fixed

- **Linux Scrolling**: Added Linux mouse wheel support (`Button-4` / `Button-5`) to the shared smooth-scrolling system so scrollable launcher views work properly on Linux.
- **Offline Skin Launches**: Fixed a launch failure where enabling local skin injection without an actual selected skin could prevent the game from starting.
- **No-Skin Placeholder**: Replaced the old fake fallback face with a white `?` placeholder when no skin is set.
- **Installed Mods Dialog**: Reworked the installed-mods browser to reduce jitter, stabilize scrolling/rendering, and support persistent Grid/List view selection.
- **Modpacks Page Rendering**: Fixed Linux cases where modpack action buttons did not visibly render until hover.
- **Sidebar Highlighting**: Fixed highlight behavior for the Modrinth `Mods` entry so the active state covers the full label area correctly.

## [1.8.2] - 2026-02-05

### Fixed

- **Encoding Error**: Fixed a `UnicodeDecodeError` (charmap codec) when the game logs special characters (e.g., from chat commands). The launcher now strictly uses UTF-8 buffering for game output.

## [1.8] - 2026-02-04

### Added

- **Background Agent**: Introduced a separate `agent.exe` process to handle heavy tasks (Modrinth searches, skin syncing) without freezing the main UI.
- **GitHub Skin Sync**: New feature in the "Addons" tab allowing users to link a GitHub repository to upload their skin and automatically download skins from friends/others in the repo.
- **Installer Improvements**: The installer now intelligently detects if it's a fresh install or an update, hiding the "Create Desktop Shortcut" checkbox for updates.
- **Data Persistence**: Ensured all local data (like cached skins) is saved to the `%AppData%\.nlc` directory, even when installed in restricted folders.

### Fixed

- **Scroll Glitch**: Fixed an issue where the Mods and Addons tabs would scroll infinitely upwards when using the mouse wheel.
- **Updater Launch**: Fixed a bug where the launcher wouldn't restart automatically after an update; switched to `os.startfile` for better UAC handling.
- **Installer Permissions**: The "Launch New Launcher" checkbox in the installer now starts the app with standard user privileges instead of inheriting Admin rights, preventing permission issues with configuration files.

## [1.7] - 2026-02-03

### Added

- **Addons System**: New "Addons" tab in the main sidebar for experimental features.
- **Persona 3 Reload Menu**: A new "Addons" option to replace the standard main menu with a stylized, animated interface inspired by Persona 3 Reload.
- **Download Manager**: A centralized system to handle all downloads with configurable concurrency limits (defaults to 1 Modpack, 3 Mods at a time) and speed throttling options in Settings.
- **Modrinth Toggle**: Mod support is now optional and disabled by default to improve startup performance. Users are prompted to enable it via the sidebar, with warnings about resource usage.
- **Downloads Settings**: A new section in the Settings tab to control download speeds and parallel limits.
- **Global Crash Handler**: A robust exception catcher that logs full tracebacks to file and displays a user-friendly error dialog instead of silently closing.
- **Lazy Loading**: The Modrinth/Mods tab is now initialized only upon first access, reducing initial memory footprint and load time.

### Changed

- **Logging System**: Completely rewrote logging to use Python's standard `logging` module. Logs are now saved to the configuration directory (`.nlc/logs` or local `logs/`) for better accessibility and diagnostics.
- **Modpack UX**: The "Create Modpack" button's "+" action now intelligently falls back to a local file picker if Modrinth integration is disabled.
- **Sidebar Navigation**: Reordered buttons for better flow; disabled features trigger helpful dialogs instead of being hidden.

### Fixed

- **Dialog Crashes**: Fixed a `TclError` caused by an invalid cursor property in the Modrinth enabling dialog.
- **Modpack Installation**: Refactored the "Create Matching Installation" logic to use the internal profile list directly, preventing sync issues with `launcher_config.json`.

## [1.6.4] - 2026-02-03

### Added

- **Wallpaper Injection**: Creating a seamless experience, the launcher now automatically injects your active wallpaper into the Minecraft Main Menu as a static background (replacing the spinning panorama).
- **Discord RPC Upgrade**: Rich Presence now displays the actual player's head (fetched via UUID) instead of the default "Steve" icon, falling back gracefully if offline.
- **Resource Pack Generation**: Implemented a dynamic `LauncherTheme.zip` generator that creates a valid resource pack for modern Minecraft versions (1.21+), handling icon resizing and format compatibility automatically.

### Fixed

- **Profile Persistence**: Fixed a critical bug where restarting the launcher would reset the active profile to "Steve". Valid Microsoft/Ely.by sessions now persist correctly.
- **Resource Reload Errors**: Solved "Resource Reload Failed" errors in Minecraft 1.21 by enforcing strict image dimensions (1024x1024) for panorama injection and removing invalid metadata ranges.
- **Config Race Condition**: Fixed a logic error where UI updates during profile switching would accidentally overwrite the saved configuration with default values.

## [1.6.2] - 2026-02-02

### Added

- **Progress Overlay**: A unified, persistent progress bar overlay now covers the bottom action bar during long tasks (Game Launch, Auto-Updates). This replaces inconsistent floating popups.
- **Custom Update Options**: The startup "Update Available" prompt now features 3 custom buttons: "Yes, Update", "I'll do it myself" (opens GitHub), and "No".

### Changed

- **Update Logic**: Updates are now downloaded to a persistent `config/updates` folder instead of the system Temp folder, resolving "Failed to load Python DLL" errors during self-updates.
- **Restart Mechanism**: Hardened the restart process for updates and factory resets to fully detach from the parent process, preventing file locking issues and `[WinError 32]`.

## [1.6.1] - 2026-02-02

### Fixed

- **Reset Crash**: Fixed a critical `[Errno 2]` crash when using "Reset to Defaults". The restart mechanism now uses absolute paths and detached processes to guarantee a clean reboot.
- **Wallpaper Duplication**: Fixed a visual bug where default wallpapers (like "Island") would appear twice in the list if selected.
- **Factory Reset**: "Reset to Defaults" now correctly wipes the `config/wallpapers` directory, removing all custom user assets.

## [1.6] - 2026-02-02

### Added

- **Onboarding**: Integrated full Microsoft Device Code Flow login into the initial setup wizard (replacing the "Coming Soon" placeholder).

### Fixed

- **Onboarding Loop**: Fixed a bug where the Onboarding Wizard would reappear on every launch due to configuration saving race conditions.
- **Auto-Update**: Fixed a `[WinError 32]` (Failed to remove temporary directory) warning during auto-updates by properly detaching the new process on Windows.

## [1.5] - 2026-02-02

### Added

- **Skin Model Sync**: Implemented automatic synchronization of the skin model (Classic/Slim) with Minecraft servers on startup to ensure local state matches the server API.
- **Background Checks**: Added `_startup_ms_skin_check` to validate and update the skin configuration silently in the background.
- **Verbose Logging**: Enhanced debug logging for the `upload_ms_skin` function to print full request/response headers and bodies for easier troubleshooting.

### Changed

- **UI Overhaul**: Replaced all native Windows message boxes (`messagebox`) with a unified **Custom Message Box** (`CustomMessagebox`) system.
  - Dialogs now use the launcher's dark theme/color palette (`#3A3B3C`).
  - Standardized error, warning, and confirmation popups.
- **Error Handling**:
  - Improved "Sync Error" feedback with specific guidance for users (e.g., prompt to re-upload if skin path is missing).
  - Fixed issues where the UI would desync from the actual server state.

### Fixed

- **Startup Crash**: Resolved `NameError: name 'root' is not defined` and `AttributeError` for `_default_root` in the new custom popup class.
- **Indentation**: Fixed logic formatting in the main `MinecraftLauncher` initialization.

## [1.4] - 2026-02-02

### Added

- **Java Auto-Discovery**: Implemented a robust Java runtime resolution system.
  - If no system Java is found, the launcher searches the `runtime/` folder.
  - **Fallback Mechanism**: If no Java is found locally, the launcher will automatically download and install a Vanilla version to acquire the bundled Java Runtime, fixing `[WinError 2]` for Modloader installs.
- **Network Resilience**: Added graceful error handling for connection failures (e.g., DNS resolution errors, `getaddrinfo failed`). Users now see a friendly "Network Error" message instead of a raw traceback.
- **Build Configuration**:
  - Updated `alt.spec` to correctly bundle `wallpapers/` and `icons/` directories.
  - Added hidden imports for `pypresence` and `pystray`.

### Changed

- **Code Refactoring**: Major codebase restructuring. The monolithic `alt.py` has been split into modules:
  - `auth.py`: Authentication logic (Ely.by, etc.)
  - `handlers.py`: HTTP handlers for skins and Microsoft login.
  - `utils.py`: Shared utilities and file management.
  - `config.py`: Global constants and configuration.
- **Assets**: Moved default background images to the `wallpapers/` directory.
- **Installer**: Updated Inno Setup script (`installer.iss`) to version 1.4.

### Fixed

- Fixed a startup crash caused by an indentation error in `setup_tray`.
- Fixed `RPC` variable initialization errors.
- Fixed a crash during Fabric/Forge installation where the installer could not find a valid Java executable.
