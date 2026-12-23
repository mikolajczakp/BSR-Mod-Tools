@echo off
setlocal
cd /d "%~dp0modmenu" || exit /b 1
cargo test --locked --offline --release --target i686-pc-windows-msvc track_type:: -- --test-threads=1
if errorlevel 1 exit /b 1
cargo build --locked --offline --release --target i686-pc-windows-msvc
if errorlevel 1 exit /b 1
echo Built modmenu\target\i686-pc-windows-msvc\release\bamms.dll
echo No game files were changed.
