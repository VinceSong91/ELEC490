# ASCC sensor scripts (Raspberry Pi 5)

These scripts run **on the Raspberry Pi**, not directly on macOS. Your Mac can edit files, copy them to the Pi, and execute them over SSH.

## Contents

- `all_sensors.py` — combined three ultrasonic sensors + rotating LiDAR; stationary diagnostic.
- `three_sensors.py` — standalone ultrasonic sensor test (reconstructed from our discussion; not your original file).
- `lidar_debug.py` — passive serial debugging (reconstructed).
- `lidar_scan_test.py` — send scan command and inspect raw bytes (reconstructed).
- `lidar_distance.py` — decode scan packets to distance ranges (reconstructed).
- `run_on_pi.sh` — helper for running combined program on Pi.

The combined `all_sensors.py` is the previously created file. The other standalone files are recreated equivalents, not guaranteed byte-for-byte copies of earlier local scripts.

## Wiring

| Ultrasonic | TRIG BCM | ECHO BCM |
|---|---:|---:|
| Front | 17 | 23 |
| Left | 27 | 24 |
| Right | 22 | 25 |

All HC-SR04 Echo pins must be level-shifted to 3.3 V with resistor dividers. LiDAR is USB serial `/dev/ttyUSB0`, 128000 baud.

## Set up Raspberry Pi (SSH from Mac)

```bash
ssh vince@raspberrypi.local
sudo apt update
sudo apt install -y python3-lgpio python3-serial
```

If `raspberrypi.local` doesn't resolve, use `vince@<PI_IP>` instead.

## Copy from Mac to Pi

In **Mac Terminal**, after unzipping and `cd`-ing into this folder:

```bash
scp *.py run_on_pi.sh vince@raspberrypi.local:~/
```

Or use the Pi IP in place of `raspberrypi.local`.

## Run from Mac Terminal (execution occurs on Pi)

```bash
ssh vince@raspberrypi.local 'cd ~ && python3 all_sensors.py'
```

Or open an interactive SSH session and run:

```bash
ssh vince@raspberrypi.local
python3 all_sensors.py
```

To change the warning threshold:

```bash
ssh vince@raspberrypi.local 'python3 ~/all_sensors.py --threshold 75'
```

To run standalone tests, replace `all_sensors.py` with one of the other scripts.

## GPIO busy

Stop old sensor scripts with **Ctrl+C**, not Ctrl+Z. Suspended scripts can retain GPIO pins. In the same SSH session run `jobs -l`; if needed `kill <PID>` for a stopped script. Never run `three_sensors.py` and `all_sensors.py` simultaneously: they claim the same GPIO pins. Only one LiDAR serial reader should run at a time.

## Safety and calibration

This is for **stationary testing only**. LiDAR model and angle orientation are unverified; sector directions are provisional. Invalid/missing data must not be treated as a safe-to-drive signal. Do not connect this diagnostic warning to motor control without independent emergency-stop safeguards and calibration. Keep cart motors disabled while testing.
