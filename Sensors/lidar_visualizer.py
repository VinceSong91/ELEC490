#!/usr/bin/env python3
"""ASCC LiDAR live radar. Run --pi on Raspberry Pi; --mac on Mac.

Requires pyserial on Pi and matplotlib on Mac.
Angles are provisional YDLIDAR AA55 format; calibrate before use.
"""
import argparse
import json
import math
import subprocess
import sys
import time


def pi_mode(args):
    import serial
    ser = serial.Serial(args.port, args.baud, timeout=0.15)
    last_emit = time.monotonic()
    points = []
    try:
        ser.reset_input_buffer()
        ser.write(b'\xa5\x60')
        ser.flush()
        while True:
            if ser.read(1) != b'\xaa' or ser.read(1) != b'\x55':
                continue
            h = ser.read(8)
            if len(h) != 8:
                continue
            n = h[1]
            if not 1 <= n <= 100:
                continue
            raw = ser.read(2*n)
            if len(raw) != 2*n:
                continue
            checksum = 0x55aa
            for i in range(0, 8, 2):
                checksum ^= int.from_bytes(h[i:i+2], 'little')
            for i in range(0, len(raw), 2):
                checksum ^= int.from_bytes(raw[i:i+2], 'little')
            if checksum != 0:
                continue
            fsa = int.from_bytes(h[2:4], 'little')
            lsa = int.from_bytes(h[4:6], 'little')
            start = (fsa >> 1)/64.0
            end = (lsa >> 1)/64.0
            if not (0 <= start < 360 and 0 <= end < 360):
                continue
            span = (end-start) % 360
            for i in range(n):
                distance_mm = int.from_bytes(raw[2*i:2*i+2], 'little') / 4.0
                if not args.min_cm*10 <= distance_mm <= args.max_cm*10:
                    continue
                angle = (start + span*i/max(1, n-1)) % 360
                # Provisional YDLIDAR angle correction; model-dependent.
                correction = math.degrees(math.atan(
                    (21.8*(155.3-distance_mm))/(155.3*distance_mm)))
                angle = (angle + correction) % 360
                points.append([round(angle, 2), round(distance_mm/10, 2)])
            now = time.monotonic()
            if now-last_emit >= 0.12:
                print(json.dumps({'points': points[-2500:], 'time': time.time()}), flush=True)
                points = []
                last_emit = now
    except KeyboardInterrupt:
        pass
    finally:
        try:
            ser.write(b'\xa5\x65')
        except Exception:
            pass
        ser.close()


def mac_mode(args):
    import matplotlib.pyplot as plt
    from matplotlib.animation import FuncAnimation
    cmd = ['ssh', '-T', args.host, 'python3', '-u', args.remote,
           '--pi', '--port', args.port, '--baud', str(args.baud),
           '--min-cm', str(args.min_cm), '--max-cm', str(args.max_cm)]
    print('Connecting to', args.host, '...', file=sys.stderr)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=None,
                            text=True, bufsize=1)
    import threading
    import queue
    q = queue.Queue(maxsize=4)
    def reader():
        for line in proc.stdout:
            try:
                obj = json.loads(line)
                if q.full():
                    q.get_nowait()
                q.put_nowait(obj)
            except (ValueError, queue.Full, queue.Empty):
                pass
    threading.Thread(target=reader, daemon=True).start()

    fig, ax = plt.subplots(figsize=(8, 8))
    fig.canvas.manager.set_window_title('ASCC LiDAR Radar')
    ax.set_aspect('equal')
    ax.set_xlim(-args.max_cm, args.max_cm)
    ax.set_ylim(-args.max_cm, args.max_cm)
    ax.set_xlabel('Right (-) / Left (+)   [cm]')
    ax.set_ylabel('Rear (-) / Front (+)   [cm]')
    ax.grid(alpha=0.3)
    ax.axhline(0, color='gray', lw=0.6)
    ax.axvline(0, color='gray', lw=0.6)
    ax.plot(0, 0, 'ks', ms=9)
    ax.annotate('FRONT', (0, args.max_cm*0.93), ha='center', weight='bold')
    ax.annotate('REAR', (0, -args.max_cm*0.93), ha='center')
    ax.annotate('LEFT', (args.max_cm*0.91, 0), ha='center')
    ax.annotate('RIGHT', (-args.max_cm*0.91, 0), ha='center')
    scatter = ax.scatter([], [], s=8, c=[], cmap='turbo',
                         vmin=0, vmax=args.max_cm)
    fig.colorbar(scatter, ax=ax, label='Distance (cm)', shrink=0.75)
    title = ax.set_title('Waiting for LiDAR data...')
    cache = []
    last_packet = 0
    def update(_):
        nonlocal cache, last_packet
        while not q.empty():
            item = q.get_nowait()
            last_packet = time.monotonic()
            for angle, dist in item['points']:
                calibrated = (args.offset + args.direction*angle) % 360
                theta = math.radians(calibrated)
                # 0 front (+Y), 90 left (+X), 270 right (-X)
                cache.append((dist*math.sin(theta), dist*math.cos(theta),
                              dist, last_packet))
        cutoff = time.monotonic()-args.age
        cache = [p for p in cache if p[3] >= cutoff]
        if cache:
            scatter.set_offsets([[p[0], p[1]] for p in cache])
            scatter.set_array(__import__('numpy').array([p[2] for p in cache]))
            title.set_text(f'ASCC LiDAR | {len(cache)} recent points | '
                           f'nearest {min(p[2] for p in cache):.1f} cm | '
                           f'offset {args.offset}° | direction {args.direction:+d}')
        else:
            scatter.set_offsets(__import__('numpy').empty((0, 2)))
            scatter.set_array(__import__('numpy').array([]))
            title.set_text('Waiting for scan data... check SSH / LiDAR')
        if proc.poll() is not None:
            title.set_text(f'Pi reader exited (code {proc.returncode})')
        return scatter, title
    ani = FuncAnimation(fig, update, interval=120, cache_frame_data=False)
    try:
        plt.show()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()


def main():
    parser = argparse.ArgumentParser(description='ASCC LiDAR radar over SSH')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--pi', action='store_true', help='Read LiDAR on Pi, emit JSON')
    mode.add_argument('--mac', action='store_true', help='Show radar on Mac')
    parser.add_argument('--host', default='vince@raspberrypi.local')
    parser.add_argument('--remote', default='/home/vince/lidar_visualizer.py')
    parser.add_argument('--port', default='/dev/ttyUSB0')
    parser.add_argument('--baud', type=int, default=128000)
    parser.add_argument('--min-cm', type=float, default=12)
    parser.add_argument('--max-cm', type=float, default=500)
    parser.add_argument('--offset', type=float, default=0,
                        help='Degrees to rotate measured angle toward front')
    parser.add_argument('--direction', type=int, choices=(-1, 1), default=1,
                        help='Use -1 if left/right are reversed')
    parser.add_argument('--age', type=float, default=1.0,
                        help='Seconds to keep points on radar')
    args = parser.parse_args()
    if args.pi:
        pi_mode(args)
    else:
        mac_mode(args)

if __name__ == '__main__':
    main()
