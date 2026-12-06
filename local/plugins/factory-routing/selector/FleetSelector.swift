import SwiftUI
import Foundation

struct Fleet: Decodable, Identifiable {
    let id: String
    let label: String
    let minimum: Int
    let maximum: Int
    let isDefault: Bool
}

struct Selection: Decodable {
    let fleet: String
    let revision: Int
    let profiles: [Fleet]
    let limits: [String: Int]

    var label: String {
        profiles.first { $0.id == fleet }?.label ?? fleet
    }
}

struct AdapterError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}

enum FleetAdapter {
    static func run(_ arguments: [String]) async throws -> Selection {
        try await Task.detached {
            guard let python = Bundle.main.object(forInfoDictionaryKey: "FleetPython") as? String,
                  let bridge = Bundle.main.url(forResource: "bridge", withExtension: "py") else {
                throw AdapterError(message: "Reinstall Factory Fleet Selector through Skills.")
            }
            let command = Process()
            command.executableURL = URL(fileURLWithPath: python)
            command.arguments = ["-I", "-B", bridge.path] + arguments
            command.standardInput = FileHandle.nullDevice
            let output = Pipe()
            command.standardOutput = output
            command.standardError = output
            try command.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            command.waitUntilExit()
            guard command.terminationStatus == 0 else {
                let description = String(decoding: data, as: UTF8.self)
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                throw AdapterError(message: description.isEmpty ? "Factory could not read or save the fleet." : description)
            }
            return try JSONDecoder().decode(Selection.self, from: data)
        }.value
    }
}

@MainActor
final class FleetMenu: ObservableObject {
    @Published var saved: Selection?
    @Published var fleet = ""
    @Published var limit = 1
    @Published var busy = false
    @Published var error: String?

    var choice: Fleet? { saved?.profiles.first { $0.id == fleet } }

    func load() async {
        await update(["fleet-status"])
    }

    func choose(_ id: String) {
        fleet = id
        limit = saved?.limits[id] ?? 1
    }

    func apply(restore: Bool = false) async {
        guard let saved else { return }
        let change = restore ? ["--restore"] : ["--fleet", fleet, "--limit", String(limit)]
        await update(["fleet-apply", "--expected-revision", String(saved.revision)] + change)
    }

    private func update(_ arguments: [String]) async {
        guard !busy else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            let result = try await FleetAdapter.run(arguments)
            saved = result
            choose(result.fleet)
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct FleetPopover: View {
    @ObservedObject var menu: FleetMenu

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Factory fleet").font(.headline)
            if let saved = menu.saved {
                Text("Active on this Mac: \(saved.label)").foregroundStyle(.secondary)
                Picker("Fleet", selection: Binding(get: { menu.fleet }, set: menu.choose)) {
                    ForEach(saved.profiles) { profile in
                        Text(profile.isDefault ? profile.label + " (default)" : profile.label)
                            .tag(profile.id)
                    }
                }
                if let choice = menu.choice {
                    Picker("Maximum simultaneous assignments", selection: $menu.limit) {
                        ForEach(choice.minimum...choice.maximum, id: \.self) { number in
                            Text(String(number)).tag(number)
                        }
                    }
                    .disabled(choice.minimum == choice.maximum)
                }
                HStack {
                    Button("Restore Baseline defaults") { Task { await menu.apply(restore: true) } }
                    Spacer()
                    Button("Apply") { Task { await menu.apply() } }
                        .keyboardShortcut(.defaultAction)
                        .disabled(menu.fleet == saved.fleet && menu.limit == saved.limits[saved.fleet])
                }
            }
            if menu.busy {
                ProgressView().controlSize(.small).accessibilityLabel("Checking Factory settings")
            }
            if let error = menu.error {
                Text(error).foregroundStyle(.red).textSelection(.enabled)
                Button("Reload settings") { Task { await menu.load() } }
            }
            Divider()
            Button("Quit Fleet Selector") { NSApplication.shared.terminate(nil) }
        }
        .padding(16)
        .frame(width: 360)
        .disabled(menu.busy)
        .task { await menu.load() }
    }
}

@main
struct FleetSelector: App {
    @StateObject private var menu = FleetMenu()

    var body: some Scene {
        MenuBarExtra {
            FleetPopover(menu: menu)
        } label: {
            Label(menu.saved.map { "Fleet: " + $0.label } ?? "Fleet", systemImage: "slider.horizontal.3")
                .task { await menu.load() }
        }
        .menuBarExtraStyle(.window)
        .defaultSize(width: 360, height: 260)
    }
}
