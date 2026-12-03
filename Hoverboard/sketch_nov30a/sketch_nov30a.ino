// Golf cart - Stage 1 test: ESP32 controls STOP and BRAKE on one ZS-X11H.
// Speed is still set by the blue knob on the ZS-X11H.
//
// Wiring (one controller):
//   ESP32 GND     -> ZS-X11H GND (right terminal)
//   ESP32 GPIO 23 -> ZS-X11H STOP   (open-drain: LOW = stop, released = run)
//   ESP32 GPIO 27 -> ZS-X11H BRAKE  (HIGH = brake)
//
// Serial Monitor at 115200 baud. Commands:
//   g = go (runs for 5 seconds max, then stops on its own)
//   s = stop
//   b = brake, then stop

const int STOP_PIN  = 23;
const int BRAKE_PIN = 27;
const unsigned long RUN_TIMEOUT_MS = 5000;   // safety: auto-stop after 5 s

bool running = false;
unsigned long runStart = 0;

void stopMotor() {
  digitalWrite(STOP_PIN, LOW);     // pull STOP to GND -> motor stops
  running = false;
}

void releaseStop() {
  digitalWrite(STOP_PIN, HIGH);    // open-drain: HIGH = let go (never drives 3.3V)
}

void setup() {
  // Hold the motor stopped as early as possible after boot.
  pinMode(STOP_PIN, OUTPUT_OPEN_DRAIN);
  digitalWrite(STOP_PIN, LOW);

  pinMode(BRAKE_PIN, OUTPUT);
  digitalWrite(BRAKE_PIN, LOW);    // brake off

  Serial.begin(115200);
  delay(200);
  Serial.println("Ready. Commands: g = go (5 s max), s = stop, b = brake");
}

void loop() {
  if (Serial.available()) {
    char c = Serial.read();

    if (c == 'g') {
      digitalWrite(BRAKE_PIN, LOW);
      releaseStop();
      running = true;
      runStart = millis();
      Serial.println("GO (auto-stop in 5 s)");
    }
    else if (c == 's') {
      stopMotor();
      Serial.println("STOP");
    }
    else if (c == 'b') {
      digitalWrite(BRAKE_PIN, HIGH);   // brake on
      delay(500);
      stopMotor();
      digitalWrite(BRAKE_PIN, LOW);    // brake off, motor held by STOP
      Serial.println("BRAKE, then STOP");
    }
    // other characters (like Enter) are ignored
  }

  // Safety timeout
  if (running && millis() - runStart > RUN_TIMEOUT_MS) {
    stopMotor();
    Serial.println("Timeout: stopped");
  }
}