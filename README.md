# PiChord Android
Landscape, offline Android WebView port of the supplied PiChord project. The original seven files are unchanged in `original-pi/`.

## Build
Requires JDK 17, Android SDK platform 35, build tools 35.0.0, and Gradle 8.9.
Run `gradle :app:assembleDebug`. The APK is at `app/build/outputs/apk/debug/app-debug.apk`.

## GitHub Actions
Upload the contents of this folder to a GitHub repository (including `.github/workflows/android.yml`). Push to trigger the build, or open Actions → Build PiChord APK → Run workflow. Open the completed run and download the `PiChord-debug-APK` artifact. Extract it and install the APK on Android. Android may ask you to allow installation from the app you use to open the APK.

## Use
Tap Start PiChord to initialize audio. Hold the numbered pads to play. Modifiers latch; controls change key, scale, preset, volume, mode and tempo. Loop arms recording; play to start, then it loops after the selected number of bars. Loop again arms overdub; Undo removes the last layer and Clear resets. Bars cycles 1/2/4 when idle. Requires an up-to-date Android System WebView with AudioWorklet support. No network permission is requested.

## Implementation and limitations
The chord definitions, preset parameters, modes and loop controls are ported from the original. The landscape layout is adapted rather than pixel-identical. The Web Audio worklet implements oscillators, envelopes, glide, stereo placement and effects, but is not bit-identical to the NumPy/SciPy synthesizer. Filter, chorus, timing and some mode interactions differ. Audio latency depends on the device and WebView; interactive audio is requested, not guaranteed. Backgrounding silences playback. This is a debug build, not a signed release for distribution.

## Tests
`node tests/smoke.cjs` checks JavaScript execution and basic audio rendering. The workflow also runs syntax checks and compiles the Android APK. Local Android compilation and device playback were not verified in the project-generation environment (no Android SDK/Gradle installed).
