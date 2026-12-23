# Big Scale Racing • Early Access 11A

Nieoficjalny mod na Windows 10/11 x64 dla posiadaczy **Big Scale Racing 1.11 B**. To wydanie testowe z instalatorem skryptowym. Instalacja kompiluje mod lokalnie. ZIP nie zawiera gry ani samochodów Re-Volt. Potrzebujesz internetu i kilku GB miejsca poza narzędziami programistycznymi.

## Przygotowanie

1. Uruchom własną grę, ustaw język angielski, zapisz konfigurację i zamknij grę. Sprawdź, czy obok `Big Scale Racing.exe` są `Data`, `Config.ini` oraz `bamms.dll`. Użyj czystej instalacji. Obsługiwany jest jeden sprawdzony wariant plików 1.11 B.
2. Zainstaluj [Python 3.12 x64](https://www.python.org/downloads/windows/) z pip, Tcl/Tk i programem py. W [Visual Studio Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) zaznacz **Desktop development with C++**, narzędzia MSVC x86/x64 i Windows SDK.
3. Zainstaluj [Rust przez rustup](https://rustup.rs/) z domyślną konfiguracją stable MSVC. Po instalacji otwórz ponownie Eksplorator lub zaloguj się ponownie, jeśli system nie widzi narzędzi.

## Instalacja i pierwszy wyścig

1. [Pobierz ZIP Early Access](https://github.com/mikolajczakp/BSR-Mod-Tools/archive/refs/heads/preview-10a4.zip). Wybierz **Wyodrębnij wszystkie** do krótkiej ścieżki poza grą, np. `C:\BSR-Setup`. Wejdź do folderu zawierającego `Install.cmd`.
2. Kliknij dwukrotnie **Install.cmd** jako zwykły użytkownik. Podaj pełną ścieżkę folderu oryginalnej gry, np. `C:\Games\Big Scale Racing`. Nie wskazuj samego EXE.
3. Naciśnij **Enter**, aby przyjąć `%LOCALAPPDATA%\BSR-EarlyAccess`, albo podaj nowy, jeszcze nieistniejący folder poza grą i instalatorem. Nie wybieraj katalogu z poprzednią wersją.
4. Poczekaj na **Gotowe**. Instalator pobierze obsługę x86 i biblioteki Pythona, zbuduje mod i przygotuje prywatne dane gry. Nie zamykaj okna podczas kompilacji. Gra się nie uruchomi.
5. Naciśnij **Win+R**, wpisz `%LOCALAPPDATA%\BSR-EarlyAccess` i zatwierdź lub otwórz wybrany folder docelowy. Uruchamiaj przez **BSR Launcher.cmd**. Możesz utworzyć do niego skrót na pulpicie. Nie przenoś zainstalowanego folderu.
6. W launcherze wybierz grę, potem **Single-Player → Practice → Official → Real80 → GO!**. Strzałki góra/dół wybierają opcję, lewo/prawo zmieniają wartość. Tab przełącza sekcje, Enter zatwierdza, Esc wraca. W menu Practice i Quick Race klawisz R pokazuje rekordy.

## Co testować

- W Practice i Quick Race sprawdź warunki pogodowe, kierunki i trasy. W **Track Type → Custom** znajdziesz EA_Loop. Edytor uruchomisz z launchera. Po eksporcie trasy zamknij i uruchom ponownie grę.
- **Single-Player → Championship** oferuje Sprint Cup i World Championship na 12 aut. New Season rozpoczyna sezon, Continue go wznawia, Standings pokazuje tabelę. Punktacja po pełnym finale World Championship nadal wymaga potwierdzenia.
- To wersja testowa. Na czystym komputerze nie potwierdziliśmy jeszcze całego procesu od instalacji do mety. Możliwe są błędy startu, grafiki i AI.

## Rozwiązywanie problemów

- **Nieobsługiwana wersja** — instalator sprawdza EXE i bibliotekę silnika. Przy obecności `!Backup_oem` używa oryginałów z tego katalogu. Nie pobieraj przypadkowych DLL i nie podmieniaj plików ręcznie.
- **Brak link.exe, SDK lub Rust** — uzupełnij składniki z sekcji przygotowania. **Błąd pip** — sprawdź dostęp do internetu i wersję Pythona. Zajrzyj do `install.log` w katalogu docelowym. Plik `INCOMPLETE.txt` oznacza nieukończoną instalację. Ponów w nowym folderze.
- **Gra nie startuje** — sprawdź działanie oryginału, konfigurację i [biblioteki Visual C++ x86](https://aka.ms/vs/17/release/vc_redist.x86.exe). Uruchom przez launcher. Log startowy znajdziesz w `BSR_Diagnostics\5X2\library.log`.

## Zgłaszanie błędów i aktualizacja

[Zgłoś błąd na GitHubie](https://github.com/mikolajczakp/BSR-Mod-Tools/issues/new). Podaj wersję 11A, Windows, etap instalacji lub tryb, tor, pogodę, liczbę AI, kroki, wynik oczekiwany i faktyczny. Dodaj końcówkę odpowiedniego logu po usunięciu danych osobowych. Nie publikuj plików gry ani całego profilu.

Przed aktualizacją zamknij grę i zachowaj foldery `BSR_Diagnostics\5X2\Game` (zapisy i konfiguracja), `CustomTracks` i `BSR_AI_WORKSPACE\WORLD_PROJECTS` (projekty). Nową wersję instaluj oddzielnie. Nie kopiuj całego starego Game na nową wersję. Migracja zapisów nie jest automatyczna. Aby odinstalować mod, po zabezpieczeniu własnych danych usuń wyłącznie utworzony katalog Early Access. Oryginał pozostaje bez zmian.
