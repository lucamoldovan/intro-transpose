# Casa Pâinii Music Prep

A local macOS music-preparation app for ProPresenter. This branch includes a React browser interface served by a local Python backend, while the earlier Tkinter desktop prototype remains available. It can register multiple MP3s and safely replace only the selected managed asset at its existing path.

## Current safety model

- **Explicit original-master setup:** the app does not silently create a master during the first update. You must confirm that the selected MP3 is the untouched original.
- **Multiple assets:** add several MP3 files at once, or scan a folder to register every MP3 in it. The list shows the filename and parent folder so similarly named assets can be distinguished. Each selection retains its full original path and filename.
- **One master per asset path:** each selected ProPresenter asset has its own protected master and manifest under `~/Library/Application Support/CasaPainiiMusicPrep/Masters/`. Asset identity is path-specific, so two files with the same filename in different folders are treated separately.
- **No cumulative transposition:** every weekly render starts from that protected master, never from last week's output.
- **Key detection uses the master:** it cannot accidentally analyze last week's transposed version.
- **Major/minor warning:** ordinary pitch shifting moves the tonic but preserves the original harmony/mode. If the target mode differs, the app explains the limitation and asks for explicit confirmation rather than silently pretending to change the arrangement.
- **External-change detection:** the app hashes the managed asset and stops if it has been changed outside the app since the last verified update.
- **Validated rendering:** FFmpeg decodes the complete MP3 stream and measures it for silence; the app also checks sample data, duration, sample rate and mono/stereo layout. Rendered audio is checked again after MP3 encoding, with tighter duration tolerance and codec headroom before replacement. Original ID3 tags and embedded cover art are carried into the rendered MP3.
- **Journaled replacement:** the app records the pending output hash before replacing the file. If the app or Mac stops mid-update, the next launch can determine whether to finish or clear the interrupted transaction.
- **Atomic replacement:** the validated file is staged in the same folder and swapped into place with `os.replace`.
- **One recovery copy:** before each replacement, the current managed MP3 is copied to `~/Library/Application Support/CasaPainiiMusicPrep/Recovery/`. This is a single rolling recovery file per asset, not a weekly export folder.
- **No ProPresenter database edits:** the app only replaces the selected MP3 file. ProPresenter may still cache audio already loaded in memory.

## Multiple-asset workflow

1. Click **Add MP3s** to choose individual files, or **Scan folder** to register all MP3s directly inside a selected folder.
2. Select the exact asset in the list. The full path is shown above it, including its filename and extension.
3. Each selected file has its own original master, key confirmation, and recovery copy. Setting up one file does not initialize or overwrite another.
4. The app replaces only the selected file at its existing path and with its existing filename. It does not rename files, move them, or touch neighboring MP3s.

The folder scan is non-recursive: it scans the selected folder itself, not nested subfolders. The current build accepts MP3 files only.

## Weekly workflow

1. On first setup, select the actual managed ProPresenter MP3 from the asset list.
2. Click **Set Original Master** and confirm the selected file is the untouched original. Repeat setup separately for every other asset you want to prepare.
3. Detect the original key from the master, then verify it by ear and correct it if needed.
4. Click **Confirm original key**. This confirmation is remembered separately for each selected asset.
5. Choose the key of Sunday's first song.
6. Generate a transposed preview. Listen to the original master, then listen to the transposed preview in the browser.
7. If major/minor mode differs, read the warning and decide whether tonic-only transposition is appropriate. Click **Update ProPresenter** only after you are happy with the preview, then confirm the replacement.
8. Verify playback in ProPresenter before service. If it plays the old audio, reload the media or restart ProPresenter and verify again.

## Important music limitation

Pitch shifting moves every note by the same number of semitones. It does not rewrite the harmony. For example, shifting C Major up two semitones produces D Major, not D Minor. The app can still move the tonic when the target mode differs, but it warns that the intro keeps its original mode. If the intro itself must become major or minor, it needs a different arrangement or source recording.

The shortest chromatic interval is used. At exactly six semitones, the app consistently chooses +6.

## ProPresenter behavior

Replacing a file at the same path preserves the filesystem path, but it does not guarantee ProPresenter will refresh media already loaded in memory. This must be tested on the actual ProPresenter Mac. The app does not modify ProPresenter's internal database or force a reload.

## Build on the target Mac

Build on the Mac that will run the app so the bundle matches its CPU architecture.

1. Install Python 3.10–3.12.
2. Open Terminal in this repository.
3. Run:
   ```bash
   chmod +x build_mac.sh
   ./build_mac.sh
   ```
4. Move `dist/Casa Painii Music Prep.app` into Applications.
5. On first launch, macOS may ask for access to the Desktop or other protected folders. Grant access to the ProPresenter media folder.

## Tests

Run the unit tests from the repository root:

```bash
python -m unittest discover -s tests -v
```

These tests cover key parsing, semitone calculation, mode mismatch protection, per-file identity, protected-master integrity, real mono pitch shifting, stereo channel preservation, rendered pitch accuracy, duration preservation and transactional replacement/recovery. macOS permissions, PyInstaller packaging and ProPresenter refresh still require testing on the target Mac.

## Technical stack

Python, FastAPI, React, TypeScript, Vite, librosa, NumPy, SoundFile and imageio-ffmpeg. The optional desktop prototype also uses Tkinter and PyInstaller.


## Local web app (React + FastAPI)

The `web/white-navy-music-prep` branch adds a white-and-navy browser interface while keeping the existing Python audio engine and its protected-master / recovery transaction logic.

On the Mac that owns the ProPresenter media:

1. Install Python 3.10–3.12 and Node.js (npm included).
2. Open Terminal in the repository folder.
3. Run:

   ```bash
   chmod +x run_web.sh
   ./run_web.sh
   ```

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

The launcher creates or reuses `.venv`, installs the web dependencies, builds the React interface, and starts FastAPI bound to localhost. Keep Terminal open while using the app; press Ctrl+C to stop it. The macOS native file picker is used to add MP3s or scan a media folder, so the browser never receives arbitrary filesystem access.

The web workflow retains multiple MP3 assets, protected original masters, per-asset key settings, key detection and confirmation, major/minor mode warning, validated transposition, a pre-replacement transposed playback preview, explicit replacement confirmation, and the existing recovery / atomic replacement safeguards. The original master is used for the original playback player. The transposed preview is not applied until **Update ProPresenter** is confirmed.

Audio remains on the Mac. The app does not upload audio or edit ProPresenter database files. ProPresenter may cache media already loaded in memory; verify playback in ProPresenter after replacement.

The previous Tkinter prototype remains available as `app.py`; the web app is started with `./run_web.sh`.
