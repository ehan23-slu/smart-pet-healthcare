# SmartPet: synthetic BLE-only abnormality test. Not real sensor data.
# Run from Thonny, not as main.py. Use a dedicated adult-dog test profile.
import bluetooth
import network
import os
import ubinascii
import struct
import time

# Disable Pico Wi-Fi; iPhone must still have internet access.
wlan = network.WLAN(network.STA_IF)
wlan.active(False)
print("Pico Wi-Fi disabled. SIMULATED DATA ONLY.")

ble = bluetooth.BLE()
ble.active(True)
ble.gap_advertise(None)

SERVICE_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef0")
HEART_RATE_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef1")
SPO2_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef2")
TEMPERATURE_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef3")
MEASUREMENT_PACKET_UUID = bluetooth.UUID("12345678-1234-5678-1234-56789abcdef4")

value_flags = bluetooth.FLAG_READ | bluetooth.FLAG_NOTIFY
pet_health_service = (
    SERVICE_UUID,
    (
        (HEART_RATE_UUID, value_flags),
        (SPO2_UUID, value_flags),
        (TEMPERATURE_UUID, value_flags),
        (MEASUREMENT_PACKET_UUID, value_flags),
    ),
)
((heart_rate_handle, spo2_handle, temperature_handle, measurement_packet_handle),) = (
    ble.gatts_register_services((pet_health_service,))
)

# 14-byte packet, but reserve 20 bytes for simplicity.
ble.gatts_set_buffer(measurement_packet_handle, 20, False)

# Initial values are intentionally not presented as actual measurements.
ble.gatts_write(heart_rate_handle, b"measuring")
ble.gatts_write(spo2_handle, b"measuring")
ble.gatts_write(temperature_handle, b"measuring")
ble.gatts_write(measurement_packet_handle, b"")

name = "PetHealthMonitor"
name_bytes = name.encode("utf-8")
advertising_data = (
    bytes([2, 0x01, 0x06])
    + bytes([len(name_bytes) + 1, 0x09])
    + name_bytes
)

_IRQ_CENTRAL_CONNECT = 1
_IRQ_CENTRAL_DISCONNECT = 2
connections = set()

def ble_irq(event, data):
    if event == _IRQ_CENTRAL_CONNECT:
        conn_handle, _, _ = data
        connections.add(conn_handle)
    elif event == _IRQ_CENTRAL_DISCONNECT:
        conn_handle, _, _ = data
        connections.discard(conn_handle)
        ble.gap_advertise(100_000, adv_data=advertising_data)

ble.irq(ble_irq)
ble.gap_advertise(100_000, adv_data=advertising_data)
print("BLE advertising as:", name)


def notify_handle(handle):
    for conn_handle in tuple(connections):
        try:
            ble.gatts_notify(conn_handle, handle)
        except OSError:
            pass


def publish_value(handle, value, digits=1):
    if value is None:
        payload = b"measuring"
    elif digits == 2:
        payload = ("{:.2f}".format(value)).encode("utf-8")
    else:
        payload = ("{:.1f}".format(value)).encode("utf-8")

    # Store the current value for clients that perform a manual Read.
    ble.gatts_write(handle, payload)
    notify_handle(handle)


def publish_heart_rate(value):
    publish_value(heart_rate_handle, value, digits=1)


def publish_spo2(value):
    publish_value(spo2_handle, value, digits=1)


def publish_temperature(value):
    publish_value(temperature_handle, value, digits=2)


def publish_live_values(hr_value, spo2_value, temp_value):
    # Existing UI behavior remains unchanged.
    publish_heart_rate(hr_value)
    publish_spo2(spo2_value)
    publish_temperature(temp_value)


def new_measurement_identity():
    # 64 random bits. The SAME identity is used by BLE and Wi-Fi.
    # Keeping the raw ID at 8 bytes lets the complete BLE record fit
    # inside a 20-byte notification payload.
    raw_id = os.urandom(8)
    measurement_id = "p_" + ubinascii.hexlify(raw_id).decode()
    return raw_id, measurement_id


def publish_measurement_packet(raw_id, hr, spo2, temperature):
    # Only publish a complete record. The three live characteristics above
    # can still say "measuring" independently.
    if hr is None or spo2 is None or temperature is None:
        return

    hr_x10 = int(round(float(hr) * 10))
    spo2_x10 = int(round(float(spo2) * 10))
    temp_x100 = int(round(float(temperature) * 100))

    # > = big-endian, 8s = 8-byte ID, H/H = unsigned 16-bit, h = signed 16-bit
    payload = struct.pack(">8sHHh", raw_id, hr_x10, spo2_x10, temp_x100)

    ble.gatts_write(measurement_packet_handle, payload)
    notify_handle(measurement_packet_handle)


# =========================================================
# =========================================================

CASES = {
    "1": ("Normal", 90.0, 98.0, 38.5),
    "2": ("Low HR", 45.0, 98.0, 38.5),
    "3": ("High HR", 190.0, 98.0, 38.5),
    "4": ("Low SpO2", 90.0, 88.0, 38.5),
    "5": ("Low temperature", 90.0, 98.0, 35.0),
    "6": ("High temperature", 90.0, 98.0, 41.0),
    "7": ("All abnormal", 190.0, 88.0, 41.0),
}

try:
    while True:
        print("\nSelect a case (adult dog test profile):")
        for key in sorted(CASES):
            print(key, CASES[key])
        choice = input("Case 1-7, or q to quit: ").strip().lower()
        if choice == "q":
            break
        if choice not in CASES:
            print("Invalid case")
            continue
        if not connections:
            print("No BLE connection. Connect app and retry.")
            continue
        label, hr, spo2, temp = CASES[choice]
        raw_id, measurement_id = new_measurement_identity()
        publish_live_values(hr, spo2, temp)
        publish_measurement_packet(raw_id, hr, spo2, temp)
        print("SIMULATED:", label, hr, spo2, temp)
        print("Measurement ID:", measurement_id)
        time.sleep_ms(300)
finally:
    ble.gap_advertise(None)
    ble.active(False)
