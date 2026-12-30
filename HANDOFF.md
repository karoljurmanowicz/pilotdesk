# PilotDesk – przekazanie projektu (handoff)

Stan na: **2026-12-30** · ostatnie wydanie: **3.13** · na gałęzi roboczej gotowa **3.14** (testy CI zielone,
**czeka na zgodę użytkownika na wydanie**) · repozytorium **github.com/karoljurmanowicz/pilotdesk** (**publiczne**)
· gałąź robocza: `claude/nice-babbage-ol4b2p`

Plik dla osoby (albo kolejnej sesji Claude), która przejmuje prace. Najpierw przeczytaj **§3 „Co teraz”**.

---

## 0. Aktualizacja – 3.15 (najświeższe, ważniejsze niż §3)

- 3.14 jest wydana. Serwer pośredniczący działa na **domowym serwerze użytkownika** (Ubuntu, dostęp SSH przez jego
  Tailscale; Claude nie ma dostępu). Użytkownik **nie chce zmieniać routera ani wpisywać kodów**, a program ma być
  prosty także dla obcych osób, które go pobiorą.
- Rozwiązanie (3.15): WebSocket w `pd_wsock.py` (klient) i `pd_relay.py` (ten sam port 47900 rozpoznaje TCP / WebSocket),
  ruch idzie istniejącym **tunelem Cloudflare** (kontener `cloudflared`), tryb `--public` (`PUBLIC=1` w instalatorze)
  bez klucza, z limitami na IP. Adres wbudowany: `DEFAULT_RELAY` w `pd_common.py` (za zgodą użytkownika jawny);
  wybór serwera: `relay_settings(cfg)`. Droga przez prawdziwy Cloudflare sprawdzona (logowanie, dane, 110 s ciszy).
- Do potwierdzenia: prawdziwa sesja między komputerami użytkownika przez internet (hotspot, Tailscale wyłączony).
- Test: `python scripts/test_relay.py` (także w CI).

## 1. Czym jest PilotDesk

Własny zdalny pulpit (w stylu TeamViewer/AnyDesk) do łączenia się między **własnymi komputerami użytkownika**
(Windows 10/11). Python 3.12 + customtkinter, budowany do jednego pliku `PilotDesk.exe` (PyInstaller onefile),
który jest jednocześnie instalatorem. Interfejs i komunikaty – **po polsku**.

Funkcje: sterowanie w oknie sesji z kartami; wideo H.264 (tryb „ostry tekst” 4:4:4) z zapasowym JPEG; menu „Skala
obrazu” (Dopasuj / ostre piksele / 100 / 150 / 200 %) i zmiana rozdzielczości komputera zdalnego; dźwięk (Opus);
wspólny schowek tekst + pliki (Ctrl+C/Ctrl+V); menedżer plików w stylu Eksploratora (drzewo + kolumny, przeciąganie
między panelami); przeciąganie plików z Eksploratora na okno sesji – plik ląduje **dokładnie w miejscu upuszczenia**
na komputerze zdalnym (pulpit / folder / program); czat; tryb prywatności; zdalny restart z ponownym łączeniem;
Wake-on-LAN; połączenia bez hasła z „Akceptuj/Odrzuć” + „Zapamiętaj ten komputer”; wyszukiwanie po ID w LAN
i Tailscale bez serwera; połączenie zwrotne; **łączenie po ID przez internet przez własny serwer pośredniczący**;
wspólna mysz i klawiatura (przejście kursorem przez krawędź); usługa Windows (ekran logowania/UAC, programy
uruchomione jako administrator); automatyczne aktualizacje z GitHub Releases (także usługi); dziennik zdarzeń
z wykrywaniem zawieszeń; „Sprawdź połączenie” (diagnoza krok po kroku) i „Zapisz raport” (zip z dziennikami).

## 2. Użytkownik i jego środowisko

- Pisze po polsku, **nie jest programistą** – proste instrukcje krok po kroku, jak najprostsza obsługa.
- **Wydanie (push na `main`) tylko po jego wyraźnej zgodzie** – zapytaj przed każdym wydaniem (inaczej
  zabezpieczenia sesji blokują push).
- Dwa komputery z Windows w tej samej sieci domowej:
  - **PC 1** – komputer, z którego zwykle steruje; monitor **4K**; ma Tailscale.
  - **PC 2** – Windows 11, monitor 1080p, Wi-Fi + druga karta Ethernet do drukarki (ta karta ma problematyczny
    DNS). **Nie da się zainstalować Tailscale.** Działa w **trybie usługi systemowej**, bo program drukarki
    (PrintExp) chodzi jako administrator i bez usługi Windows blokuje w nim kliknięcia (UIPI).
  - Nazw komputerów, ID i adresów **nie zapisujemy w repozytorium** (jest publiczne) – zobacz w programie albo
    zapytaj użytkownika.
- Chce dostępu **„jak TeamViewer”: z każdej sieci, za darmo, bez Tailscale**. Ma **VPS z dostępem SSH**, na którym
  stoi jego strona www → serwer pośredniczący PilotDesk ma stanąć obok strony (osobny port 47900).
  **Nikt (także Claude) nie ma dostępu do tego VPS-a** – instalację robi użytkownik sam, wg instrukcji.

## 3. Co teraz (priorytet)

1. **Wydać 3.14** po zgodzie użytkownika (push gałęzi na `main`, workflow zbuduje i opublikuje). Skrypt instalacji
   serwera pobiera się z `main`, więc bez wydania nowa wersja skryptu (klucz + kod serwera) nie jest dostępna.
2. **Przeprowadzić użytkownika przez instalację serwera na VPS** (krok po kroku, po polsku):
   1. Zalogować się przez SSH (Windows: Terminal / PowerShell: `ssh użytkownik@adres-serwera`).
   2. Wkleić: `curl -fsSL https://raw.githubusercontent.com/karoljurmanowicz/pilotdesk/main/scripts/install_relay.sh | sudo bash`
   3. Skopiować wypisany **KOD SERWERA** (`adres:47900#klucz`) – nie udostępniać innym.
   4. Jeśli dostawca VPS ma w panelu zaporę (Firewall / Security Group) – otworzyć **TCP 47900**.
   5. Na **każdym** komputerze: PilotDesk → Ustawienia → Serwer pośredniczący → wkleić kod → **Zapisz** (na dole).
      Na PC 2 (tryb usługi) zapis trafia do `host.json` usługi – agent sam się przełączy.
   6. Sprawdzić: na ekranie „Połącz” w karcie „Ten komputer” ma być „… · dostępny z internetu”; z innej sieci
      (np. telefon jako hotspot) połączyć się po ID. W razie problemu: „Sprawdź połączenie” (sprawdza serwer,
      klucz i czy drugi komputer jest na nim zarejestrowany).
   Jeżeli to jednak nie VPS (cPanel/DirectAdmin) – nie zadziała; alternatywa: darmowy Oracle Cloud „Always Free”.
3. **Niepotwierdzone przez użytkownika na prawdziwych komputerach** (w CI na Windows działa): upuszczanie
   z Eksploratora w miejscu (3.13), pliki przez schowek w trybie usługi (3.11–3.13), zmiana rozdzielczości zdalnej,
   jakość obrazu na 4K, przycisk „Napraw usługę”. Przy zgłoszeniu: poprosić o „Zapisz raport” z obu komputerów.
4. Pomysły na później: podpis cyfrowy exe (SmartScreen, antywirusy); przejście z onefile na onedir (szybszy start,
   koniec problemów z procesem-opakowaniem); domyślny serwer pośredniczący bez wpisywania kodu wymagałby
   przechowywania adresu poza publicznym repo (np. „kod konfiguracji” przekazywany między komputerami w LAN).

## 4. Historia problemów i wnioski techniczne (najważniejsze – nie powtarzać błędów)

| Wersja | Problem użytkownika | Przyczyna → naprawa |
|---|---|---|
| 3.6 | Kliknięcia nie działają (ruch tak) | „Wspólna mysz”: pynput przekazuje programowe ruchy do `EdgeSwitch` w tym samym procesie → zdalny ruch do krawędzi przełączał mysz i haki `suppress=True` zjadały kliknięcia. `EdgeSwitch` ignoruje `injected` i ruchy do 1 s po zdalnym wejściu. Mysz w Windows przez własne `SendInput` (`pd_winutil.mouse_*`) z kontrolą wyniku. |
| 3.7 | Po włączeniu usługi brak połączeń | Usługa działa z kopii w Program Files bez reguły zapory (dla SYSTEM Windows nie pyta). `set_firewall_rules` przy instalacji i starcie usługi. |
| 3.8 | Zawieszona kopia; „Połączenie zostało zamknięte” | Drugie uruchomienie wykrywa zawieszoną kopię (sygnał życia) i ją zamyka; elewacja (UAC) poza wątkiem okna; host wysyła jawny powód odmowy (`_refuse`); „Sprawdź połączenie”, „Zapisz raport”. |
| 3.9 | Okno zawiesza się na stałe | **Cykliczny GC w wątku pobocznym niszczył obiekty Tk** (CTkFont) → zakleszczenie z `Thread.start()`. `gc.disable()` w `run_gui` + `App._gc_tick` w wątku okna. **Nie włączać GC w procesie okna.** |
| 3.9 | „Połączenie zostało zamknięte” (PC 2) | **Onefile = 2 procesy** (opakowanie + program); usługa zabijała tylko opakowanie → osierocony agent działał z podmienionego exe („Error -3 while decompressing data”). `kill_stray_agents()` (PowerShell CIM po `--agent`), agent kończy pracę, gdy exe się zmienił. |
| 3.9 | Zamykanie okna wisi | `makefile().close()` czeka na blokadę czytającego wątku → `_shutdown(sock)`. |
| 3.9 | Błędy odczytu `sc`/`netsh` | Wyjście w kodowaniu konsoli → `encoding="oem", errors="replace"` (`CON_ENC`). |
| 3.10 | Okienko „Sesja zdalna aktywna” przeszkadza | Minimalizacja do karteczki „● Zdalnie” (`ConnectedBanner`), zapamiętane. Celowo nie da się ukryć całkiem. |
| 3.11 | Słaba jakość 1080p na 4K | Domyślnie 4 Mbit/s i 4:2:0 + rozmyte skalowanie. Teraz libx264 yuv444p + CRF, limit skalowany do pikseli, skala ≈2× → NEAREST. |
| 3.11 | Ctrl+C/Ctrl+V plików nie działa | `OpenClipboard(NULL)` + `EmptyClipboard` → `SetClipboardData` cicho zawodzi. Okno-właściciel schowka na wątek. **SYSTEM (agent) nie dostaje danych CF_HDROP użytkownika** → w trybie usługi pliki zgłasza okno programu (`_clip_watch` → `clip_files`). |
| 3.11 | — | Przeciąganie z Eksploratora (tkdnd): **soundcard ustawiał COM wątku okna na MTA**, a OLE wymaga STA → tkdnd ładowany zaraz po utworzeniu okna (`pd_files.preload`), MTA trzyma osobny wątek. |
| 3.12 | „Usługa systemowa nie odpowiada” po aktualizacji | Okno prosiło agenta o aktualizację; aktualizator był potomkiem agenta, a zatrzymanie usługi robiło `taskkill /T` → zabijało aktualizator. `_kill` zamyka tylko procesy `--agent`; aktualizator zawsze uruchamia usługę (finally). Przycisk „Napraw usługę”. |
| 3.13 | Plik ma lądować tam, gdzie upuszczam | `pd_dragdrop.drop_at`: OLE `DoDragDrop` z obiektem danych powłoki (`SHCreateDataObject`) i **własnym IDropSource przez ctypes** (pywin32 gubił wynik `QueryContinueDrag` → wieczne przeciąganie). **Bez wciśniętego przycisku Windows nie przekazuje ruchów do pętli DoDragDrop** → przycisk wciskany na prawie niewidocznym własnym okienku, puszczany gdy cel przyjmie (`GiveFeedback`). Tryb usługi: upuszcza okno programu (konto użytkownika). Pliki agenta w Temp użytkownika (C:\Windows\Temp jest dla użytkownika nieczytelny). |
| 3.14 | Dostęp z każdego miejsca, za darmo | Własny serwer pośredniczący na VPS użytkownika: klucz + „kod serwera”, `parse_relay_code`, trasa w `ok["_route"]`, jakość „Zrównoważona” przez internet i auto-obniżanie przy RTT > 45 ms, `pd_diag.check_relay`, TCP_NODELAY w relay. |

## 5. Architektura (pliki)

| Plik | Rola |
|---|---|
| `launcher.py` | Punkt wejścia exe; błędy startu → `error.log`; `--selftest PLIK.json` (CI: moduły, H.264, SendInput, DEVMODE, tkdnd) |
| `pilotdesk.py` | Okno główne `App` (Połącz, Komputery, Mysz i klawiatura, Dostęp, Ustawienia, Aktualizacje), `InstallWindow`, CLI i tryby: `--service`, `--agent`, `--install-service`, `--uninstall-service`, `--service-update`, `--apply-update`, `--host` |
| `pd_common.py` | `VERSION`, protokół i szyfrowanie, konfiguracja, transfer plików, `list_dir`/`list_roots`, `user_home`/`known_folder` (także dla SYSTEM), `parse_relay_code`, `service_mode()` |
| `pd_host.py` | `HostService` (nasłuch TCP z portami zapasowymi, relay, discovery, połączenie zwrotne, jawna odmowa), `HostSession` (ekran, wejście, schowek, pliki, prywatność, rozdzielczość, upuszczanie `drop_files`) |
| `pd_viewer.py` | `SessionsWindow` (karty), `SessionView` (obraz, skala, wejście, ponowne łączenie, jakość wg trasy, upuszczanie plików), `ChatWindow`, `ConnectedBanner` |
| `pd_files.py` | Menedżer plików w stylu Eksploratora (`ExplorerPane`, `FileManager`), `enable_file_drop` / `preload` (tkdnd) |
| `pd_dragdrop.py` | Upuszczanie plików w punkcie ekranu (OLE przez ctypes), `save_to_desktop` |
| `pd_clipfiles.py` | `ClipboardSync` (tekst + pliki), CF_HDROP z oknem-właścicielem, `clip_temp_root` (Temp użytkownika) |
| `pd_kvm.py` | Wspólna mysz: `KvmLink`, `EdgeSwitch`, `ArrangementCanvas` |
| `pd_discovery.py` | UDP 47802: wyszukiwanie po ID (broadcast, Tailscale, zapamiętane IP), `request_callback` |
| `pd_media.py` | H.264 (PyAV: libx264 → h264_mf → nvenc/qsv/amf), Opus, dźwięk |
| `pd_winutil.py` | SendInput, rozdzielczość (`display_modes`…), prywatność, BlockInput, `sync_input_desktop`, UIPI, `run_elevated` |
| `pd_service.py` | Usługa + agent (token SYSTEM w sesji użytkownika), kanał 127.0.0.1:47803 (`ControlServer` / `ServiceHostProxy`), zapora, aktualizacja usługi, `kill_stray_agents` |
| `pd_update.py` / `pd_net.py` | Aktualizacje (GitHub Releases, JSON URL albo lokalny plik JSON); HTTPS z truststore, zapasowy DNS, proxy |
| `pd_install.py` | Instalacja, skróty, autostart, jedna instancja (TCP 47801, „ok/hung <pid>”), zamykanie zawieszonej kopii |
| `pd_diag.py` | „Sprawdź połączenie” (`check_target`, `check_relay`) i „Zapisz raport” |
| `pd_log.py` | Dziennik (`%LOCALAPPDATA%\PilotDesk\pilotdesk.log`; usługa: `%PROGRAMDATA%\PilotDesk\logs\`), `UiWatchdog` |
| `pd_ui.py` / `pd_theme.py` | Komponenty i wygląd (§7) |
| `pd_relay.py` + `scripts/install_relay.sh` | Serwer pośredniczący (asyncio, bez zależności) i jego instalator (systemd, zapora, klucz, kod serwera) |
| `scripts/ci_*.py` | Testy na Windows w CI (usługa, tryb aplikacji, schowek, upuszczanie, aktualizacja usługi) |

Porty: TCP 47800 (bezpośrednie; zapasowe 47810…), UDP 47802 (discovery/callback), TCP 47801 (jedna instancja,
localhost), TCP 47803 (agent ↔ okno, localhost), TCP 47900 (serwer pośredniczący).

Konfiguracja: `~/.pilotdesk.json` (użytkownik). W trybie usługi ustawienia udostępniania (ID, hasło, zapamiętane
komputery, serwer pośredniczący) w `%PROGRAMDATA%\PilotDesk\host.json`; przeglądający też bierze adres serwera
z `hcfg` (host.json w trybie usługi).

## 6. Protokół (v2, `PROTO = 2`)

- Ramki: 4 B długości + AES-256-GCM (licznik jako nonce, osobne klucze w obie strony). Uzgadnianie: jawne hello
  hosta (sól, nonce, X25519, `pw`, `ask`; albo `error` = jawna odmowa) → klient (nonce, X25519, `mode`) → klucze
  HKDF(ECDH ‖ scrypt(hasło) albo zera). `device_pub/device_sig` (Ed25519) → „Zapamiętaj ten komputer”.
- Typy: `M_JSON=1`, `M_FRAME=2` (JPEG), `M_FILE=3`, `M_VIDEO=4` (H.264), `M_AUDIO=5` (Opus). Maks. 2 niepotwierdzone
  klatki (`ack`, limit 5 s). JSON hosta przez kolejkę `outq`.
- Ważniejsze wiadomości JSON: `mouse_move/mouse_btn/wheel/key`, `settings` (jakość), `clipboard`, `clip_files_*`,
  `file_begin/end` (`dest`, `clip`, `:desktop:`), `drop_files` (id, names, x, y), `display_modes`,
  `set_resolution`/`resolution_result`, `notice`, `ls`/`get`/`mkdir`/`delete`/`rename`, `reboot`, `privacy`.
- Kanał agent ↔ okno (JSON w liniach): okno → `hello`, `kick`, `chat`, `answer`, `update`, `clip_files`,
  `drop_result`; agent → `status` (z `version`), `sessions`, `log`, `chat`, `ask`, `drop`.
- Relay: `register` (ID + sekret), `connect` (ID), `accept` (sesja); klucz serwera w każdym żądaniu.

## 7. Zasady wyglądu (nie wracać do „AI slop”)

Neutralne szarości (`#09090B` tło, `#111114` powierzchnie, cienkie obramowania), **jeden kolor sygnałowy**
(zielony `#3DD68C`), główny przycisk = biała „pigułka”, etykiety sekcji mono wersalikami z linią, czcionki Geist /
Geist Mono w `fonts/`. Bez gradientów i emoji. Wyjątek na prośbę użytkownika: menedżer plików ma ikony w stylu
Windows (żółte foldery, dyski). Inspiracja: getduodesk.vercel.app.

## 8. Budowanie, wydania, CI

- **Wydanie = `VERSION` w `pd_common.py` + wpis `## X.Y` w `CHANGELOG.md` + push na `main`** (tylko za zgodą
  użytkownika). `.github/workflows/build.yml` (windows-latest): zależności → `build_exe.py` → autotest
  `--selftest` → wydanie `vX.Y` (exe + `.sha256`). Programy sprawdzają aktualizacje przy starcie i co 12 h; usługa
  po 2 min i co 3 h; okno prosi starszą usługę o aktualizację.
- **Uwaga:** commit z `[skip ci]` jako najnowszy na `main` blokuje zbudowanie wydania – przed wydaniem najnowszy
  commit musi być zwykły.
- `.github/workflows/service-test.yml` – na każdy push gałęzi `claude/**`: build, autotest exe, diagnoza
  upuszczania, test usługi (`scripts/ci_service_test.py`: instalacja, sesje LAN, discovery, schowek i upuszczanie
  w trybie usługi, aktualizacja usługi na prośbę okna, ponowna instalacja, odinstalowanie) i test trybu aplikacji
  (`scripts/ci_app_test.py`: bez hasła z autoakceptacją `PILOTDESK_TEST_AUTOACCEPT=1`, drugie uruchomienie,
  upuszczanie, schowek, zawieszenia okna). Nic nie publikuje.
- Wyniki CI bez logowania: `curl https://api.github.com/repos/karoljurmanowicz/pilotdesk/actions/runs?head_sha=SHA`,
  logi: `.../actions/runs/ID/logs` (zip; plik każdego kroku osobno).
- Commity: autor `karoljurmanowicz <karoljurmanowicz@users.noreply.github.com>`, linie atrybucji wg instrukcji
  systemowej. Nie wpisywać do repo adresów, ID ani kluczy użytkownika.

## 9. Testowanie lokalnie (Linux, kontener)

- Nowy kontener nie ma zależności: `python3.12 -m pip install --break-system-packages -r requirements.txt pyflakes`,
  `python3.12 -m pip install --break-system-packages --ignore-installed Pillow` (systemowy PIL nie ma ImageTk),
  `apt-get install -y python3.12-tk xdotool xvfb`.
- Ekrany: `setsid nohup Xvfb :94 -screen 0 1920x1080x24 &` (komputer sterowany), `:95` (sterujący); zrzuty przez
  `mss`, klikanie `xdotool`.
- Host bez okna: `HOME=<katalog> DISPLAY=:94 python3.12 -u launcher.py --host` (hasło: `set_host_password`).
  Klient testowy: `open_tcp` + `viewer_handshake`. Relay lokalnie: `python3.12 pd_relay.py --host 127.0.0.1
  --key KLUCZ`, host z `relay`/`relay_key` w konfiguracji, `direct_enabled=False` wymusza drogę przez relay.
- Rzeczy tylko-Windows (SendInput, OLE, usługa, schowek plików, DEVMODE) testuje CI na windows-latest.
- Rozgłoszenia UDP w kontenerze nie wracają – discovery testuj adresem w `extra`.
