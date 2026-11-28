# Casa Pâinii Music Prep

A local macOS prototype for transposing the Sunday intro MP3 and replacing the existing ProPresenter managed asset at the same path.

## Features
- Automatic musical-key estimate using harmonic chroma and major/minor tonal profiles.
- Manual original-key correction and target-key selection.
- Semitone calculation using the shortest chromatic interval.
- Pitch shifting while preserving tempo.
- MP3 rendering and validation before replacement.
- Atomic replacement at the same path and filename.
- A pristine master stored in ~/Library/Application Support/CasaPainiiMusicPrep/Master so weekly renders never transpose last week's output.

## Default asset
~/Desktop/ProPresenter/Media/Assets/intro sound.mp3

Use “Choose MP3…” once if the actual managed asset path differs.

## Build on the target Mac
Build on the Mac that will run the app, so the bundle matches its CPU architecture.

1. Install Python 3.10–3.12.
2. Open Terminal in this repository.
3. Run:
   ```bash
   chmod +x build_mac.sh
   ./build_mac.sh
   ```
4. Move dist/Casa Painii Music Prep.app into Applications.

## First Sunday setup
1. Open the app and click Detect original key.
2. Treat the result as a suggestion. Intros with pads, modal harmony, sparse notes or changing tonal centers can fool key detection. Verify by ear or with the band.
3. Correct the original key if necessary.
4. Choose Sunday's first song key.
5. Click Generate & Update ProPresenter.
6. Verify playback in ProPresenter.

## Important ProPresenter note
Replacing a file at the same path preserves the filesystem path, but ProPresenter may cache media already loaded into memory. This prototype does not modify ProPresenter's internal database or force a media reload. Test whether the running ProPresenter instance picks up the replacement; if it does not, reload the media or restart ProPresenter before service.

## Safety behavior
The app renders and validates a new MP3 before replacing the managed asset. It keeps one pristine master internally, but does not create weekly backup files. If the original MP3 is replaced manually after first setup, remove the private master only if you intentionally want to establish a new source master.

## Technical stack
Python, Tkinter, librosa, NumPy, SoundFile and bundled FFmpeg from imageio-ffmpeg.
