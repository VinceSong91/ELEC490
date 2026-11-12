#!/usr/bin/env python3
"""YDLIDAR-style distance packets; quarter-mm encoding is model-dependent."""
import serial

def read_packet(ser):
    while True:
        if ser.read(1)!=b'\xaa':continue
        if ser.read(1)==b'\x55':break
    h=ser.read(8)
    if len(h)!=8 or not 1<=h[1]<=100:return []
    data=ser.read(h[1]*2)
    if len(data)!=h[1]*2:return []
    expected=int.from_bytes(h[6:8],'little')
    check=0x55AA
    for i in (0,2,4):check^=int.from_bytes(h[i:i+2],'little')
    for i in range(0,len(data),2):check^=int.from_bytes(data[i:i+2],'little')
    if check!=expected:return []
    vals=[int.from_bytes(data[i:i+2],'little')/40 for i in range(0,len(data),2)]
    return [v for v in vals if 12<=v<=800]

with serial.Serial('/dev/ttyUSB0',128000,timeout=0.5) as ser:
    ser.reset_input_buffer()
    try:
        ser.write(b'\xa5\x60');ser.flush()
        print('Distance test. Ctrl+C to stop.')
        while True:
            vals=read_packet(ser)
            if vals:print(f'Samples: {len(vals):2} | Nearest: {min(vals):.1f} cm | Farthest: {max(vals):.1f} cm')
    except KeyboardInterrupt:print('\nStopping')
    finally:ser.write(b'\xa5\x65');ser.flush()
