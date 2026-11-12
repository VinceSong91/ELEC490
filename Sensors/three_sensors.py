#!/usr/bin/env python3
"""Three HC-SR04 sensors on Raspberry Pi 5 (stationary diagnostic)."""
import time
import lgpio
PINS = {"Front": (17,23), "Left": (27,24), "Right": (22,25)}

def distance(h,t,e):
    lgpio.gpio_write(h,t,0);time.sleep(0.000005)
    lgpio.gpio_write(h,t,1);time.sleep(0.000012)
    lgpio.gpio_write(h,t,0)
    limit=time.monotonic()+0.03
    while not lgpio.gpio_read(h,e):
        if time.monotonic()>limit:return None
    start=time.monotonic();limit=start+0.03
    while lgpio.gpio_read(h,e):
        if time.monotonic()>limit:return None
    cm=(time.monotonic()-start)*17150
    return round(cm,1) if 2<=cm<=400 else None

def main():
    h=None
    try:
        for chip in (4,0):
            try:
                h=lgpio.gpiochip_open(chip)
                for t,e in PINS.values():
                    lgpio.gpio_claim_output(h,t,0);lgpio.gpio_claim_input(h,e)
                print(f"Using gpiochip{chip}");break
            except Exception:
                if h is not None:lgpio.gpiochip_close(h)
                h=None
        if h is None:raise RuntimeError("GPIO busy or gpiochip unavailable; stop other scripts")
        while True:
            for name,(t,e) in PINS.items():
                cm=distance(h,t,e)
                print(f"{name:5}: {cm:.1f} cm" if cm is not None else f"{name:5}: NO DATA")
                time.sleep(0.07)
            print("-"*28)
            time.sleep(0.2)
    except KeyboardInterrupt:print("\nStopped")
    finally:
        if h is not None:lgpio.gpiochip_close(h)
if __name__=="__main__":main()
