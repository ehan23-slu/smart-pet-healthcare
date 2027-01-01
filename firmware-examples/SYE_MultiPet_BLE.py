# SYE Multi-pet BLE-only prototype for Raspberry Pi Pico 2 W.
# Human-finger demonstration only. No Wi-Fi or Firebase upload from Pico.
from machine import Pin, I2C
from math import sqrt
import time
import bluetooth
import struct
import os
import binascii
import network

# 1. Configuration
MAX30102_ADDRESS = 0x57
MAX30205_ADDRESS = 0x48
SAMPLE_RATE = 25  # Nominal FIFO rate; actual rate needs validation.
BUFFER_SIZE = 200
UPDATE_EVERY = 25
FINGER_THRESHOLD = 50000
HISTORY_SIZE = 5

# 2. I2C buses (GPIO numbers, NOT physical pin numbers)
# Pet 1: physical pins 24 (SDA), 25 (SCL)
i2c_pet1 = I2C(1, sda=Pin(18), scl=Pin(19), freq=10000)
# Pet 2: physical pins 21 (SDA), 22 (SCL)
i2c_pet2 = I2C(0, sda=Pin(16), scl=Pin(17), freq=10000)

# 3. Sensor setup

def check_sensors(i2c, pet_name):
    devices = i2c.scan()
    print(pet_name, 'sensors:', [hex(x) for x in devices])
    if MAX30102_ADDRESS not in devices:
        raise Exception(pet_name + ': MAX30102 not found!')
    if MAX30205_ADDRESS not in devices:
        raise Exception(pet_name + ': MAX30205 not found!')


def clear_fifo(i2c):
    for reg in (0x04, 0x05, 0x06):
        i2c.writeto_mem(MAX30102_ADDRESS, reg, b'\x00')


def setup_max30102(i2c):
    i2c.writeto_mem(MAX30102_ADDRESS, 0x09, b'\x40')
    time.sleep_ms(100)
    clear_fifo(i2c)
    i2c.writeto_mem(MAX30102_ADDRESS, 0x08, b'\x5F')
    i2c.writeto_mem(MAX30102_ADDRESS, 0x0A, b'\x27')
    i2c.writeto_mem(MAX30102_ADDRESS, 0x0C, b'\x24')
    i2c.writeto_mem(MAX30102_ADDRESS, 0x0D, b'\x24')
    i2c.writeto_mem(MAX30102_ADDRESS, 0x09, b'\x03')

# 4. Read PPG -- retain the individually read FIFO registers and recovery.

def read_ppg(i2c):
    write_ptr = i2c.readfrom_mem(MAX30102_ADDRESS, 0x04, 1)[0] & 0x1F
    overflow = i2c.readfrom_mem(MAX30102_ADDRESS, 0x05, 1)[0] & 0x1F
    read_ptr = i2c.readfrom_mem(MAX30102_ADDRESS, 0x06, 1)[0] & 0x1F
    if overflow > 0:
        print('FIFO registers:', 'WRITE:', write_ptr,
              'OVERFLOW:', overflow, 'READ:', read_ptr)
        # Stop sampling while clearing the FIFO, then restart.
        i2c.writeto_mem(MAX30102_ADDRESS, 0x09, b'\x83')
        clear_fifo(i2c)
        i2c.writeto_mem(MAX30102_ADDRESS, 0x09, b'\x03')
        return None
    available = (write_ptr - read_ptr) & 0x1F
    if available == 0:
        return []
    data = i2c.readfrom_mem(MAX30102_ADDRESS, 0x07, available * 6)
    samples = []
    for i in range(0, len(data), 6):
        red = ((data[i] << 16) | (data[i+1] << 8) | data[i+2]) & 0x3FFFF
        ir = ((data[i+3] << 16) | (data[i+4] << 8) | data[i+5]) & 0x3FFFF
        samples.append((red, ir))
    return samples

# 5. Read temperature (sensor temperature, not validated core body temp).

def read_temperature(i2c):
    data = i2c.readfrom_mem(MAX30205_ADDRESS, 0x00, 2)
    raw = (data[0] << 8) | data[1]
    if raw & 0x8000:
        raw -= 65536
    return raw * 0.00390625

# 6. Existing calculation algorithms

def median(values):
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle-1] + ordered[middle]) / 2


def calculate_heart_rate(ir_values):
    if len(ir_values) < BUFFER_SIZE:
        return None
    window = 4
    smooth = []
    for i in range(len(ir_values) - window + 1):
        total = 0
        for j in range(window):
            total += ir_values[i+j]
        smooth.append(total / window)
    mean_ir = sum(smooth) / len(smooth)
    signal = [v - mean_ir for v in smooth]
    if abs(min(signal)) > max(signal):
        signal = [-x for x in signal]
    amplitude = max(signal)
    if amplitude <= 0:
        return None
    threshold = amplitude * 0.35
    peaks = []
    for i in range(1, len(signal)-1):
        if (signal[i] > threshold and signal[i] > signal[i-1]
                and signal[i] >= signal[i+1]):
            if not peaks or i - peaks[-1] >= 8:
                peaks.append(i)
    if len(peaks) < 3:
        return None
    intervals = []
    for i in range(1, len(peaks)):
        interval = peaks[i] - peaks[i-1]
        bpm_for_interval = 60 * SAMPLE_RATE / interval
        # Existing human-finger demo range only, not an animal range.
        if 40 <= bpm_for_interval <= 180:
            intervals.append(interval)
    if len(intervals) < 2:
        return None
    bpm = 60 * SAMPLE_RATE / median(intervals)
    if bpm < 40 or bpm > 180:
        return None
    return bpm


def calculate_spo2(red_values, ir_values):
    if len(red_values) < BUFFER_SIZE or len(ir_values) != len(red_values):
        return None
    dc_red = sum(red_values) / len(red_values)
    dc_ir = sum(ir_values) / len(ir_values)
    if dc_red < FINGER_THRESHOLD or dc_ir < FINGER_THRESHOLD:
        return None
    red_variance = sum((v - dc_red)**2 for v in red_values)
    ir_variance = sum((v - dc_ir)**2 for v in ir_values)
    ac_red = sqrt(red_variance / len(red_values))
    ac_ir = sqrt(ir_variance / len(ir_values))
    if ac_ir == 0:
        return None
    R = (ac_red / dc_red) / (ac_ir / dc_ir)
    if R <= 0 or R > 2:
        return None
    # Preliminary, uncalibrated estimate.
    spo2 = -45.060 * R * R + 30.354 * R + 94.845
    if spo2 < 70 or spo2 > 100:
        return None
    return spo2

# 7. Independent sensor state for each pet

class PetSensor:
    def __init__(self, pet_name, i2c):
        self.pet_name = pet_name
        self.i2c = i2c
        self.temperature = None
        self.latest_red = None
        self.latest_ir = None
        self.last_sample_ms = time.ticks_ms()
        self.reset_measurements()

    def initialize(self):
        check_sensors(self.i2c, self.pet_name)
        setup_max30102(self.i2c)
        print(self.pet_name, 'initialized!')

    def reset_measurements(self):
        self.red_buffer = []
        self.ir_buffer = []
        self.hr_history = []
        self.spo2_history = []
        self.samples_since_update = 0
        self.heart_rate = None
        self.spo2 = None
        self.finger_present = False

    def collect_samples(self):
        samples = read_ppg(self.i2c)
        if samples is None:
            print(self.pet_name, 'FIFO overflow! Restarting collection.')
            self.reset_measurements()
            self.latest_red = None
            self.latest_ir = None
            return
        if samples:
            self.last_sample_ms = time.ticks_ms()
        elif time.ticks_diff(time.ticks_ms(), self.last_sample_ms) > 2000:
            self.reset_measurements()
            self.latest_red = None
            self.latest_ir = None
        for red, ir in samples:
            self.latest_red = red
            self.latest_ir = ir
            if ir < FINGER_THRESHOLD or red < FINGER_THRESHOLD:
                if self.finger_present:
                    print(self.pet_name, 'Finger removed.')
                    self.reset_measurements()
                continue
            if not self.finger_present:
                self.reset_measurements()
                self.finger_present = True
                print(self.pet_name, 'Finger detected!')
            self.red_buffer.append(red)
            self.ir_buffer.append(ir)
            self.samples_since_update += 1
            if len(self.red_buffer) > BUFFER_SIZE:
                self.red_buffer.pop(0)
            if len(self.ir_buffer) > BUFFER_SIZE:
                self.ir_buffer.pop(0)

    def calculate_vitals(self):
        self.temperature = read_temperature(self.i2c)
        if not self.finger_present:
            return False
        if len(self.ir_buffer) < BUFFER_SIZE:
            return False
        if self.samples_since_update < UPDATE_EVERY:
            return False
        self.samples_since_update = 0
        hr = calculate_heart_rate(self.ir_buffer)
        spo2 = calculate_spo2(self.red_buffer, self.ir_buffer)
        if hr is not None:
            self.hr_history.append(hr)
            if len(self.hr_history) > HISTORY_SIZE:
                self.hr_history.pop(0)
            self.heart_rate = median(self.hr_history)
        else:
            self.heart_rate = None
        if spo2 is not None:
            self.spo2_history.append(spo2)
            if len(self.spo2_history) > HISTORY_SIZE:
                self.spo2_history.pop(0)
            self.spo2 = median(self.spo2_history)
        else:
            self.spo2 = None
        # Only send a record after a NEW successful calculation.
        return (self.heart_rate is not None and self.spo2 is not None
                and self.temperature is not None)

    def print_vitals(self):
        print(self.pet_name + ':')
        print('  Temperature:', round(self.temperature, 2), 'C')
        if not self.finger_present:
            print('  Heart Rate: No finger')
            print('  SpO2: No finger')
        elif len(self.ir_buffer) < BUFFER_SIZE:
            print('  Collecting PPG:', len(self.ir_buffer), '/', BUFFER_SIZE)
            print('  Heart Rate: Measuring...')
            print('  SpO2: Measuring...')
        else:
            if self.heart_rate is not None:
                print('  Heart Rate:', round(self.heart_rate, 1), 'BPM')
            else:
                print('  Heart Rate: Measuring...')
            if self.spo2 is not None:
                print('  SpO2:', round(self.spo2, 1), '%')
            else:
                print('  SpO2: Measuring...')
        print('  RED:', self.latest_red, '| IR:', self.latest_ir)

# 8. BLE-only setup (Pico Wi-Fi OFF)
network.WLAN(network.STA_IF).active(False)
network.WLAN(network.AP_IF).active(False)

DEVICE_NAME = 'PetHealthMulti'
SERVICE_UUID = bluetooth.UUID('12345678-1234-5678-1234-56789abcdef0')
MEASUREMENT_PACKET_UUID = bluetooth.UUID('12345678-1234-5678-1234-56789abcdef4')
MEASUREMENT_CHARACTERISTIC = (MEASUREMENT_PACKET_UUID,
                              bluetooth.FLAG_READ | bluetooth.FLAG_NOTIFY)
PET_HEALTH_SERVICE = (SERVICE_UUID, (MEASUREMENT_CHARACTERISTIC,))

ble = bluetooth.BLE()
ble.active(True)
ble.gap_advertise(None)
ble.config(gap_name=DEVICE_NAME)
((measurement_handle,),) = ble.gatts_register_services((PET_HEALTH_SERVICE,))

connection_handle = None
_IRQ_CENTRAL_CONNECT = 1
_IRQ_CENTRAL_DISCONNECT = 2


def start_advertising():
    name = DEVICE_NAME.encode()
    payload = b'\x02\x01\x06' + bytes([len(name)+1, 0x09]) + name
    ble.gap_advertise(100000, adv_data=payload)
    print('BLE advertising:', DEVICE_NAME)


def ble_irq(event, data):
    global connection_handle
    if event == _IRQ_CENTRAL_CONNECT:
        connection_handle, _, _ = data
        print('BLE connected!')
    elif event == _IRQ_CENTRAL_DISCONNECT:
        connection_handle = None
        print('BLE disconnected!')
        start_advertising()


ble.irq(ble_irq)

# 9. Build and transmit a complete 15-byte measurement record.
# Big endian: set ID (1), measurement ID (8), HR*10 (2),
# SpO2*10 (2), signed temperature*100 (2).

def new_measurement_identity():
    raw_id = os.urandom(8)
    return raw_id, 'p_' + binascii.hexlify(raw_id).decode()


def build_packet(sensor_set_id, raw_id, hr, spo2, temperature):
    return struct.pack('>B8sHHh', sensor_set_id, raw_id,
                       int(round(hr * 10)), int(round(spo2 * 10)),
                       int(round(temperature * 100)))


def publish_measurement(sensor_set_id, pet):
    handle = connection_handle
    if handle is None or not pet.finger_present:
        return
    if pet.heart_rate is None or pet.spo2 is None or pet.temperature is None:
        return
    raw_id, measurement_id = new_measurement_identity()
    packet = build_packet(sensor_set_id, raw_id, pet.heart_rate,
                          pet.spo2, pet.temperature)
    try:
        ble.gatts_write(measurement_handle, packet)
        ble.gatts_notify(handle, measurement_handle, packet)
        print('[BLE] Sensor Set:', sensor_set_id)
        print('[BLE] Measurement ID:', measurement_id)
        print('[BLE] Packet:', binascii.hexlify(packet).decode())
        print('[BLE] Packet size:', len(packet), 'bytes')
    except OSError as error:
        print('BLE send error:', error)

# 10. Initialize sensors, then begin BLE advertising.
pet1 = PetSensor('Pet 1', i2c_pet1)
pet2 = PetSensor('Pet 2', i2c_pet2)
pet1.initialize()
pet2.initialize()
start_advertising()
print('Multi-pet BLE-only monitoring started!')
print('Place fingers on the MAX30102 sensors.')
clear_fifo(i2c_pet1)
clear_fifo(i2c_pet2)
last_print = time.ticks_ms()

# 11. Main loop
while True:
    pet1.collect_samples()
    pet2.collect_samples()
    now = time.ticks_ms()
    if time.ticks_diff(now, last_print) >= 1000:
        last_print = now
        ready_pet1 = pet1.calculate_vitals()
        ready_pet2 = pet2.calculate_vitals()
        print('\n==============================')
        pet1.print_vitals()
        print('------------------------------')
        pet2.print_vitals()
        print('==============================')
        if ready_pet1:
            publish_measurement(1, pet1)
        if ready_pet2:
            publish_measurement(2, pet2)
    time.sleep_ms(20)
