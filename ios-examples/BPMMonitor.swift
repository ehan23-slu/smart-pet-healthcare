
import Foundation
import UserNotifications
import UIKit

class BPMMonitor {

    static let shared = BPMMonitor()

    private init() {}

    // =========================================================
    // ALERT MANAGEMENT
    // =========================================================

    // Prevent repeated alerts for the same pet
    private var lastAlertTimes: [UUID: Date] = [:]
    private var lastAlertTypes: [UUID: Set<String>] = [:]

    private let alertCooldown: TimeInterval = 60

    // =========================================================
    // CHECK ALL VITAL SIGNS
    // =========================================================

    func checkVitals(
        for pet: Pet,
        bpm: Double,
        spo2: Double,
        temperature: Double
    ) {

        var abnormalities: [String] = []
        var abnormalTypes: Set<String> = []

        // 1. Heart Rate
        if !isBPMNormal(for: pet, bpm: bpm) {

            abnormalities.append(
                String(
                    format: "Heart Rate: %.1f BPM",
                    bpm
                )
            )

            let lowerLimit: Double = pet.species == .cat ? 140 : 60

            abnormalTypes.insert(
                bpm < lowerLimit ? "heartRateLow" : "heartRateHigh"
            )
        }

        // 2. Blood Oxygen Saturation
        if !isSpO2Normal(spo2: spo2) {

            abnormalities.append(
                String(
                    format: "SpO₂: %.1f%%",
                    spo2
                )
            )

            abnormalTypes.insert(
                spo2 < 95 ? "spo2Low" : "spo2High"
            )
        }

        // 3. Temperature
        if !isTemperatureNormal(
            for: pet,
            temperature: temperature
        ) {

            abnormalities.append(
                String(
                    format: "Temperature: %.2f °C",
                    temperature
                )
            )

            abnormalTypes.insert(
                temperature < 38.0
                    ? "temperatureLow"
                    : "temperatureHigh"
            )
        }

        DispatchQueue.main.async {

            // All measurements are normal
            if abnormalities.isEmpty {

                self.lastAlertTimes.removeValue(
                    forKey: pet.id
                )

                self.lastAlertTypes.removeValue(
                    forKey: pet.id
                )

                print("All vital signs are normal.")
                return
            }

            // Prevent repeated alerts
            let now = Date()

            if let lastAlert = self.lastAlertTimes[pet.id],
               let previousTypes = self.lastAlertTypes[pet.id],
               previousTypes == abnormalTypes,
               now.timeIntervalSince(lastAlert) < self.alertCooldown {

                print("Repeated alert suppressed.")
                return
            }

            let title = "⚠️ Abnormal Vital Signs"

            let message =
                "\(pet.name) has measurements outside the configured ranges:\n\n"
                + abnormalities.joined(separator: "\n")

            self.lastAlertTimes[pet.id] = now
            self.lastAlertTypes[pet.id] = abnormalTypes

            print(title)
            print(message)

          
            print(
                "Application state:",
                UIApplication.shared.applicationState.rawValue
            )

            if UIApplication.shared.applicationState == .active {

                print("DEBUG: Showing in-app alert")

                self.showInAppAlert(
                    title: title,
                    message: message
                )

            } else {

                print("DEBUG: Sending local notification")

                self.sendNotification(
                    title: title,
                    message: message
                )
            }

        }
    }

    // =========================================================
    // HEART RATE THRESHOLDS
    // =========================================================

    func isBPMNormal(
        for pet: Pet,
        bpm: Double
    ) -> Bool {

        switch pet.species {

        case .cat:

            return bpm >= 140 && bpm <= 220

        case .dog:

            if isPuppy(birthDate: pet.birthDate) {

                return bpm >= 60 && bpm <= 180

            } else {

                return bpm >= 60 && bpm <= 160
            }
        }
    }

    // =========================================================
    // SpO2 THRESHOLDS
    // Preliminary testing thresholds
    // =========================================================

    func isSpO2Normal(spo2: Double) -> Bool {

        return spo2 >= 95 && spo2 <= 100
    }

    // =========================================================
    // TEMPERATURE THRESHOLDS
    // Preliminary testing thresholds
    // =========================================================

    func isTemperatureNormal(
        for pet: Pet,
        temperature: Double
    ) -> Bool {

        switch pet.species {

        case .cat:

            return temperature >= 38.0
                && temperature <= 39.2

        case .dog:

            return temperature >= 38.0
                && temperature <= 39.2
        }
    }

    // =========================================================
    // LEGACY HEART RATE SUPPORT
    // Keep existing calls working during migration
    // =========================================================

    func isBPMNormal(
        for pet: Pet,
        bpm: Int
    ) -> Bool {

        return isBPMNormal(
            for: pet,
            bpm: Double(bpm)
        )
    }

    func checkBPM(for pet: Pet, bpm: Int) {

        if isBPMNormal(for: pet, bpm: bpm) {
            return
        }

        let title = "⚠️ Abnormal Heart Rate"

        let message =
            "\(pet.name)’s heart rate is \(bpm) BPM, which is outside the normal range."

        DispatchQueue.main.async {

            if UIApplication.shared.applicationState == .active {

                self.showInAppAlert(
                    title: title,
                    message: message
                )

            } else {

                self.sendNotification(
                    title: title,
                    message: message
                )
            }
        }
    }

    // =========================================================
    // PET AGE
    // =========================================================

    private func isPuppy(birthDate: Date) -> Bool {

        let ageInMonths = Calendar.current.dateComponents(
            [.month],
            from: birthDate,
            to: Date()
        ).month ?? 0

        return ageInMonths < 12
    }

    // =========================================================
    // LOCAL NOTIFICATION
    // =========================================================

    private func sendNotification(
        title: String,
        message: String
    ) {

        let content = UNMutableNotificationContent()

        content.title = title
        content.body = message
        content.sound = .default

        let trigger = UNTimeIntervalNotificationTrigger(
            timeInterval: 1.0,
            repeats: false
        )

        let request = UNNotificationRequest(
            identifier: UUID().uuidString,
            content: content,
            trigger: trigger
        )

        UNUserNotificationCenter.current().add(request) { error in

            if let error = error {

                print(
                    "Failed to schedule notification:",
                    error.localizedDescription
                )
            }
        }
    }

    // =========================================================
    // NOTIFICATION PERMISSION
    // =========================================================

    func requestNotificationPermission() {

        UNUserNotificationCenter.current()
            .requestAuthorization(
                options: [.alert, .sound, .badge]
            ) { granted, error in

                if let error = error {

                    print(
                        "Notification permission error:",
                        error.localizedDescription
                    )
                }

                print(
                    "Notification permission granted:",
                    granted
                )
            }
    }

    // =========================================================
    // IN-APP ALERT
    // =========================================================

    private func showInAppAlert(
        title: String,
        message: String
    ) {

        guard let windowScene =
                UIApplication.shared.connectedScenes
                    .first(where: {
                        $0.activationState == .foregroundActive
                    }) as? UIWindowScene,

              let rootVC = windowScene.windows
                .first(where: {
                    $0.isKeyWindow
                })?.rootViewController

        else {

            print("Unable to find key window.")
            return
        }

        var currentVC = rootVC

        while let presentedVC = currentVC.presentedViewController {

            currentVC = presentedVC
        }

        // Update an existing alert instead of stacking alerts
        if let existingAlert = currentVC as? UIAlertController {

            existingAlert.title = title
            existingAlert.message = message
            return
        }

        let alert = UIAlertController(
            title: title,
            message: message,
            preferredStyle: .alert
        )

        alert.addAction(
            UIAlertAction(
                title: "OK",
                style: .default
            )
        )

        currentVC.present(
            alert,
            animated: true
        )
    }
}
