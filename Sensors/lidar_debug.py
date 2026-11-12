#!/usr/bin/env python3
"""Passive serial listen only; many scanners require start-scan command."""
import serial
for baud in (128000,230400,115200,512000):
    try:
        with serial.Serial('/dev/ttyUSB0',baud,timeout=1) as ser:
            print(f"Baud {baud}: listening for 3 seconds")
            data=ser.read(200)
            print(data.hex(' ') if data else 'No incoming data (may need scan command)')
    except serial.SerialException as exc:print(f"Serial error: {exc}");break
