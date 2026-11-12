#!/usr/bin/env python3
"""YDLIDAR-style scan command/response test at 128000 baud."""
import serial,time
with serial.Serial('/dev/ttyUSB0',128000,timeout=2) as ser:
    print('Connected to LiDAR')
    ser.reset_input_buffer()
    try:
        ser.write(bytes.fromhex('A5 60'));ser.flush()
        print('Start-scan command sent')
        time.sleep(0.5)
        data=ser.read(200)
        print(f'Received {len(data)} bytes')
        print('HEX:',data.hex(' '))
    finally:
        ser.write(bytes.fromhex('A5 65'));ser.flush()
