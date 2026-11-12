
#!/usr/bin/env python3
"""
ASCC - All Sensors + LiDAR Visualizer

Raspberry Pi 5:
    python3 all_sensors.py --pi

Mac:
    python3 all_sensors.py --mac

The Mac program starts the Pi reader automatically over SSH.

Hardware:
    Front ultrasonic: TRIG GPIO17, ECHO GPIO23
    Left ultrasonic:  TRIG GPIO27, ECHO GPIO24
    Right ultrasonic: TRIG GPIO22, ECHO GPIO25

    LiDAR: /dev/ttyUSB0, baud 128000

IMPORTANT:
    HC-SR04 ECHO signals are 5V.
    Use a voltage divider on EACH ECHO pin.

    This is a diagnostic tool, not a safety-rated
    emergency-stop system.
"""

import argparse
import collections
import json
import math
import subprocess
import sys
import threading
import time


# ============================================================
# CONFIGURATION
# ============================================================

ULTRASONIC_PINS = {
    "Front": (17, 23),
    "Left": (27, 24),
    "Right": (22, 25),
}

LIDAR_PORT = "/dev/ttyUSB0"
LIDAR_BAUD = 128000

OBSTACLE_THRESHOLD_CM = 200.0

ULTRASONIC_MIN_CM = 2.0
ULTRASONIC_MAX_CM = 400.0

LIDAR_MIN_CM = 12.0
LIDAR_MAX_CM = 1000.0

# Set these after checking physical directions.
DEFAULT_OFFSET = 0.0
DEFAULT_DIRECTION = 1

# LiDAR protocol used in earlier successful tests:
# AA 55 packet header, XOR checksum, distance raw / 40 cm.
#
# Exact scanner model has not been confirmed.
# Angle correction is therefore disabled by default.

SCAN_COMMAND = bytes([0xA5, 0x60])
STOP_COMMAND = bytes([0xA5, 0x65])


# ============================================================
# ULTRASONIC SENSOR READER (PI ONLY)
# ============================================================

class UltrasonicReader:

    def __init__(self):
        import lgpio

        self.lgpio = lgpio
        self.lock = threading.Lock()

        # Pi 5 commonly exposes its header GPIO on chip 4.
        # Try chip 4 first, then chip 0.
        self.chip = None
        self.chip_number = None

        last_error = None

        for number in (4, 0):
            try:
                chip = lgpio.gpiochip_open(number)

                self.chip = chip
                self.chip_number = number
                break

            except Exception as exc:
                last_error = exc

        if self.chip is None:
            raise RuntimeError(
                f"Cannot open GPIO chip: {last_error}"
            )

        try:
            for name, (trig, echo) in ULTRASONIC_PINS.items():

                lgpio.gpio_claim_output(
                    self.chip, trig, 0
                )

                lgpio.gpio_claim_input(
                    self.chip, echo
                )

        except Exception:
            self.close()
            raise

    def measure_once(self, trig, echo):

        gpio = self.lgpio

        with self.lock:

            gpio.gpio_write(self.chip, trig, 0)
            time.sleep(0.000005)

            # 10 microsecond trigger pulse.
            gpio.gpio_write(self.chip, trig, 1)
            time.sleep(0.00001)
            gpio.gpio_write(self.chip, trig, 0)

            # Wait for ECHO to go high.
            deadline = time.monotonic() + 0.03

            while gpio.gpio_read(self.chip, echo) == 0:

                if time.monotonic() >= deadline:
                    return None

            pulse_start = time.monotonic()

            # Wait for ECHO to go low.
            deadline = pulse_start + 0.03

            while gpio.gpio_read(self.chip, echo) == 1:

                if time.monotonic() >= deadline:
                    return None

            pulse_end = time.monotonic()

        distance_cm = (
            (pulse_end - pulse_start) * 34300.0 / 2.0
        )

        if (
            ULTRASONIC_MIN_CM
            <= distance_cm
            <= ULTRASONIC_MAX_CM
        ):
            return round(distance_cm, 1)

        return None

    def read_all(self):

        readings = {}

        for name, (trig, echo) in ULTRASONIC_PINS.items():

            readings[name] = self.measure_once(
                trig, echo
            )

            # Reduce ultrasonic cross-talk.
            time.sleep(0.06)

        return readings

    def close(self):

        if self.chip is not None:

            try:
                self.lgpio.gpiochip_close(self.chip)
            except Exception:
                pass

            self.chip = None


# ============================================================
# LIDAR PACKET DECODER
# ============================================================

def decode_packet(header, sample_data):
    """
    Decode an AA 55 LiDAR scan packet.

    header:
        CT, LSN, FSA(2), LSA(2), CS(2)

    sample_data:
        LSN unsigned 16-bit samples.

    Returns:
        list of (angle_degrees, distance_cm)
    """

    if len(header) != 8:
        return []

    count = header[1]

    if count == 0:
        return []

    if len(sample_data) != count * 2:
        return []

    first_raw = int.from_bytes(
        header[2:4], "little"
    )

    last_raw = int.from_bytes(
        header[4:6], "little"
    )

    received_checksum = int.from_bytes(
        header[6:8], "little"
    )

    checksum = 0x55AA

    # XOR CT + LSN.
    checksum ^= int.from_bytes(
        header[0:2], "little"
    )

    checksum ^= first_raw
    checksum ^= last_raw

    raw_samples = []

    for index in range(count):

        start = index * 2

        raw = int.from_bytes(
            sample_data[start:start + 2],
            "little"
        )

        raw_samples.append(raw)

        checksum ^= raw

    if checksum != received_checksum:
        return []

    # Angle units: 1/64 degree, shifted right by 1.
    first_angle = (first_raw >> 1) / 64.0
    last_angle = (last_raw >> 1) / 64.0

    first_angle %= 360.0
    last_angle %= 360.0

    # Interpolate across the scan packet.
    span = (last_angle - first_angle) % 360.0

    points = []

    for index, raw in enumerate(raw_samples):

        if raw == 0:
            continue

        # Earlier working distance decoder.
        distance_cm = raw / 40.0

        if not (
            LIDAR_MIN_CM
            <= distance_cm
            <= LIDAR_MAX_CM
        ):
            continue

        fraction = (
            index / (count - 1)
            if count > 1
            else 0.0
        )

        angle = (
            first_angle + span * fraction
        ) % 360.0

        points.append((
            round(angle, 2),
            round(distance_cm, 1)
        ))

    return points


# ============================================================
# LIDAR SERIAL READER (PI ONLY)
# ============================================================

class LidarReader:

    def __init__(self):

        import serial

        self.serial = serial.Serial(
            LIDAR_PORT,
            LIDAR_BAUD,
            timeout=0.2
        )

        self.lock = threading.Lock()

        self.points = collections.deque(
            maxlen=20000
        )

        self.running = True
        self.packet_count = 0

        # Clear old serial data.
        self.serial.reset_input_buffer()

        # Start scanning.
        self.serial.write(SCAN_COMMAND)
        self.serial.flush()

        self.thread = threading.Thread(
            target=self._worker,
            daemon=True
        )

        self.thread.start()

    def _worker(self):

        serial_port = self.serial

        while self.running:

            try:

                # Find AA 55 packet start.
                first = serial_port.read(1)

                if first != b"\xAA":
                    continue

                second = serial_port.read(1)

                if second != b"\x55":
                    continue

                header = serial_port.read(8)

                if len(header) != 8:
                    continue

                sample_count = header[1]

                if not (1 <= sample_count <= 80):
                    continue

                samples = serial_port.read(
                    sample_count * 2
                )

                if len(samples) != sample_count * 2:
                    continue

                decoded = decode_packet(
                    header, samples
                )

                if not decoded:
                    continue

                timestamp = time.monotonic()

                with self.lock:

                    for angle, distance in decoded:
                        self.points.append((
                            angle,
                            distance,
                            timestamp
                        ))

                    self.packet_count += 1

            except Exception as exc:

                if self.running:
                    print(
                        f"LiDAR read error: {exc}",
                        file=sys.stderr
                    )

                time.sleep(0.1)

    def get_points(self):

        now = time.monotonic()

        with self.lock:

            # Keep only recent scan data.
            recent = [
                (angle, distance)
                for angle, distance, timestamp
                in self.points
                if now - timestamp <= 1.0
            ]

            return recent, self.packet_count

    def close(self):

        self.running = False

        try:
            self.serial.write(STOP_COMMAND)
            self.serial.flush()
        except Exception:
            pass

        try:
            self.thread.join(timeout=1.0)
        except Exception:
            pass

        try:
            self.serial.close()
        except Exception:
            pass


# ============================================================
# PI MODE: STREAM SENSOR DATA AS JSON
# ============================================================

def run_pi():

    ultrasonic = None
    lidar = None

    try:

        ultrasonic = UltrasonicReader()
        lidar = LidarReader()

        print(
            f"Using GPIO chip {ultrasonic.chip_number}",
            file=sys.stderr
        )

        while True:

            distances = ultrasonic.read_all()

            points, packet_count = lidar.get_points()

            obstacles = []

            for name, distance in distances.items():

                if (
                    distance is not None
                    and distance < OBSTACLE_THRESHOLD_CM
                ):
                    obstacles.append({
                        "sensor": name,
                        "distance_cm": distance
                    })

            lidar_nearby = [
                distance
                for angle, distance in points
                if distance < OBSTACLE_THRESHOLD_CM
            ]

            if lidar_nearby:

                obstacles.append({
                    "sensor": "LiDAR",
                    "distance_cm": round(
                        min(lidar_nearby), 1
                    )
                })

            message = {
                "time": time.time(),
                "ultrasonic": distances,
                "lidar_points": points,
                "lidar_packets": packet_count,
                "obstacles": obstacles,
                "threshold_cm": OBSTACLE_THRESHOLD_CM
            }

            print(
                json.dumps(message),
                flush=True
            )

            time.sleep(0.1)

    except KeyboardInterrupt:
        pass

    finally:

        if lidar is not None:
            lidar.close()

        if ultrasonic is not None:
            ultrasonic.close()


# ============================================================
# MAC MODE: RECEIVE PI DATA OVER SSH
# ============================================================

class RemoteSensorStream:

    def __init__(self, host):

        self.host = host

        self.lock = threading.Lock()

        self.latest = None
        self.error = None

        command = [
            "ssh",
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=8",
            host,
            "python3 -u ~/all_sensors.py --pi"
        ]

        self.process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1
        )

        self.reader_thread = threading.Thread(
            target=self._read_output,
            daemon=True
        )

        self.error_thread = threading.Thread(
            target=self._read_errors,
            daemon=True
        )

        self.reader_thread.start()
        self.error_thread.start()

    def _read_output(self):

        try:

            for line in self.process.stdout:

                try:
                    data = json.loads(line)

                    with self.lock:
                        self.latest = data

                except json.JSONDecodeError:
                    continue

        except Exception as exc:
            self.error = str(exc)

    def _read_errors(self):

        try:

            for line in self.process.stderr:
                print(
                    "Pi:", line.rstrip(),
                    file=sys.stderr
                )

        except Exception:
            pass

    def get_latest(self):

        with self.lock:
            return self.latest

    def close(self):

        if self.process.poll() is None:

            self.process.terminate()

            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()


# ============================================================
# ANGLE CALIBRATION
# ============================================================

def calibrate_angle(
    angle,
    offset,
    direction
):
    """
    Software angle convention:

        0   = Front
        90  = Left
        180 = Rear
        270 = Right

    direction = 1 or -1
    """

    return (
        direction * angle + offset
    ) % 360.0


def get_sector(angle):

    if angle >= 315 or angle < 45:
        return "Front"

    if angle < 135:
        return "Left"

    if angle < 225:
        return "Rear"

    return "Right"


# ============================================================
# MAC MODE: LIVE RADAR VISUALIZATION
# ============================================================

def run_mac(host, offset, direction):

    import matplotlib.pyplot as plt
    import numpy as np

    from matplotlib.animation import FuncAnimation

    print(f"Connecting to {host} ...")

    stream = RemoteSensorStream(host)

    fig = plt.figure(figsize=(12, 8))

    ax = fig.add_axes([
        0.06, 0.10, 0.58, 0.80
    ])

    ax.set_aspect("equal")

    # Plot radius in centimetres.
    radar_range = 500

    ax.set_xlim(-radar_range, radar_range)
    ax.set_ylim(-radar_range, radar_range)

    ax.set_facecolor("#101827")
    fig.patch.set_facecolor("#f5f6f8")

    # Distance rings.
    for radius in (100, 200, 300, 400, 500):

        circle = plt.Circle(
            (0, 0),
            radius,
            fill=False,
            color="#64748b",
            linestyle="--",
            linewidth=0.7,
            alpha=0.5
        )

        ax.add_patch(circle)

        ax.text(
            10,
            radius + 8,
            f"{radius} cm",
            color="#94a3b8",
            fontsize=8
        )

    # 200 cm threshold circle.
    threshold_circle = plt.Circle(
        (0, 0),
        OBSTACLE_THRESHOLD_CM,
        fill=False,
        color="#ef4444",
        linewidth=2,
        alpha=0.8
    )

    ax.add_patch(threshold_circle)

    ax.axhline(
        0,
        color="#64748b",
        linewidth=0.6
    )

    ax.axvline(
        0,
        color="#64748b",
        linewidth=0.6
    )

    # Centre marker.
    ax.scatter(
        [0], [0],
        s=120,
        c="#38bdf8",
        marker="s",
        zorder=5
    )

    # Coordinate convention:
    # Front is up.
    # Left is left.
    # Right is right.
    ax.text(
        0, 530, "FRONT",
        ha="center",
        fontsize=12,
        fontweight="bold"
    )

    ax.text(
        0, -545, "REAR",
        ha="center",
        fontsize=12,
        fontweight="bold"
    )

    ax.text(
        -540, 0, "LEFT",
        va="center",
        ha="center",
        fontsize=12,
        fontweight="bold"
    )

    ax.text(
        540, 0, "RIGHT",
        va="center",
        ha="center",
        fontsize=12,
        fontweight="bold"
    )

    ax.set_title(
        "ASCC - Live 360° LiDAR Radar",
        fontsize=16,
        fontweight="bold",
        pad=25
    )

    ax.set_xticks([])
    ax.set_yticks([])

    # Scatter plots for safe and nearby points.
    far_scatter = ax.scatter(
        [], [],
        s=6,
        c="#22c55e",
        alpha=0.65,
        label="200 cm or farther"
    )

    near_scatter = ax.scatter(
        [], [],
        s=12,
        c="#ef4444",
        alpha=0.85,
        label="Closer than 200 cm"
    )

    ax.legend(
        loc="lower left",
        fontsize=9
    )

    # Sensor dashboard on the right.
    status_ax = fig.add_axes([
        0.68, 0.12, 0.30, 0.76
    ])

    status_ax.axis("off")

    status_text = status_ax.text(
        0,
        1,
        "Waiting for Raspberry Pi...",
        transform=status_ax.transAxes,
        va="top",
        ha="left",
        fontsize=11,
        family="monospace",
        linespacing=1.7
    )

    def update(frame):

        data = stream.get_latest()

        if data is None:

            if stream.process.poll() is not None:
                status_text.set_text(
                    "Pi reader stopped.\n"
                    "Check the Mac Terminal\n"
                    "for SSH or sensor errors."
                )

            return (
                far_scatter,
                near_scatter,
                status_text
            )

        raw_points = data.get(
            "lidar_points", []
        )

        ultrasonic = data.get(
            "ultrasonic", {}
        )

        packets = data.get(
            "lidar_packets", 0
        )

        near_xy = []
        far_xy = []

        sector_distances = {
            "Front": [],
            "Left": [],
            "Rear": [],
            "Right": []
        }

        for raw_angle, distance in raw_points:

            angle = calibrate_angle(
                raw_angle,
                offset,
                direction
            )

            radians = math.radians(angle)

            # Front = positive Y.
            # Left = negative X.
            x = -distance * math.sin(radians)
            y = distance * math.cos(radians)

            sector = get_sector(angle)

            sector_distances[sector].append(
                distance
            )

            if distance < OBSTACLE_THRESHOLD_CM:
                near_xy.append([x, y])
            else:
                far_xy.append([x, y])

        if near_xy:
            near_scatter.set_offsets(
                np.asarray(near_xy)
            )
        else:
            near_scatter.set_offsets(
                np.empty((0, 2))
            )

        if far_xy:
            far_scatter.set_offsets(
                np.asarray(far_xy)
            )
        else:
            far_scatter.set_offsets(
                np.empty((0, 2))
            )

        lines = [
            "ULTRASONIC SENSORS",
            "------------------"
        ]

        any_obstacle = False

        for name in ("Front", "Left", "Right"):

            distance = ultrasonic.get(name)

            if distance is None:
                label = "No reading"

            elif distance < OBSTACLE_THRESHOLD_CM:
                label = f"{distance:.1f} cm  ALERT"
                any_obstacle = True

            else:
                label = f"{distance:.1f} cm  OK"

            lines.append(
                f"{name:<6}: {label}"
            )

        lines.extend([
            "",
            "LIDAR SECTORS",
            "-------------"
        ])

        for name in ("Front", "Left", "Right", "Rear"):

            values = sector_distances[name]

            if not values:
                label = "No reading"

            else:

                closest = min(values)

                if closest < OBSTACLE_THRESHOLD_CM:
                    label = f"{closest:.1f} cm  ALERT"
                    any_obstacle = True
                else:
                    label = f"{closest:.1f} cm  OK"

            lines.append(
                f"{name:<6}: {label}"
            )

        lines.extend([
            "",
            f"LiDAR packets: {packets}",
            f"LiDAR points:  {len(raw_points)}",
            f"Threshold:     {OBSTACLE_THRESHOLD_CM:.0f} cm",
            "",
            "STATUS",
            "------"
        ])

        if any_obstacle:

            lines.append(
                "OBSTACLE DETECTED!"
            )

            status_text.set_color(
                "#b91c1c"
            )

        else:

            lines.append(
                "No obstacle detected"
            )

            status_text.set_color(
                "#166534"
            )

        lines.extend([
            "",
            f"Angle offset: {offset:.1f} deg",
            f"Direction:    {direction:+d}"
        ])

        status_text.set_text(
            "\n".join(lines)
        )

        return (
            far_scatter,
            near_scatter,
            status_text
        )

    # Keep a reference to the animation.
    animation = FuncAnimation(
        fig,
        update,
        interval=200,
        blit=False,
        cache_frame_data=False
    )

    try:
        plt.show()

    finally:
        stream.close()
        plt.close(fig)


# ============================================================
# MAIN
# ============================================================

def main():

    parser = argparse.ArgumentParser(
        description="ASCC sensor visualizer"
    )

    mode = parser.add_mutually_exclusive_group(
        required=True
    )

    mode.add_argument(
        "--pi",
        action="store_true",
        help="Read sensors on Raspberry Pi"
    )

    mode.add_argument(
        "--mac",
        action="store_true",
        help="Display live radar on Mac"
    )

    parser.add_argument(
        "--host",
        default="vince@raspberrypi.local",
        help="SSH address of Raspberry Pi"
    )

    parser.add_argument(
        "--offset",
        type=float,
        default=DEFAULT_OFFSET,
        help="LiDAR angle offset in degrees"
    )

    parser.add_argument(
        "--direction",
        type=int,
        choices=[-1, 1],
        default=DEFAULT_DIRECTION,
        help="LiDAR angle rotation direction"
    )

    args = parser.parse_args()

    if args.pi:
        run_pi()

    elif args.mac:
        run_mac(
            args.host,
            args.offset,
            args.direction
        )


if __name__ == "__main__":
    main()
