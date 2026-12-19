import SwiftUI
import UIKit
import JarvisKit

/// Compact share sheet: preview, optional note, destination, Cancel / Send.
struct ShareSheetView: View {
    var extensionContext: NSExtensionContext?
    var host: UIResponder?
    var onFinish: () -> Void
    var onCancel: () -> Void

    @State private var loading = true
    @State private var draft = ShareIntake.Draft(url: nil, text: nil, imageFiles: [], previewPNGs: [])
    @State private var note = ""
    @State private var destination: ShareDestination = .ask
    @State private var channelId: String?
    @State private var pickingChannel = false
    @State private var channels: [ShareChannel] = []
    @State private var sending = false
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            Group {
                if loading {
                    ProgressView("Reading shared item…")
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                } else if pickingChannel {
                    channelList
                } else {
                    form
                }
            }
            .navigationTitle("Yamin")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel", action: onCancel)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button(pickingChannel ? "Done" : "Send") {
                        if pickingChannel {
                            pickingChannel = false
                        } else {
                            send()
                        }
                    }
                    .disabled(sending || loading || !canSend)
                }
            }
        }
        .task { await load() }
    }

    private var canSend: Bool {
        let text = ShareWording.composed(url: draft.url, text: draft.text, note: note)
        return !text.isEmpty || !draft.imageFiles.isEmpty
    }

    private var photosNeedChatDestination: Bool {
        !draft.imageFiles.isEmpty && (destination == .task || destination == .lead)
    }

    private var form: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                preview
                VStack(alignment: .leading, spacing: 6) {
                    Text("Note")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    TextField("Optional", text: $note, axis: .vertical)
                        .textFieldStyle(.roundedBorder)
                        .lineLimit(2...4)
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("Send to")
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                    destinationRow("Ask Yamin", selected: destination == .ask) {
                        destination = .ask
                        channelId = nil
                    }
                    destinationRow(channelLabel, selected: destination == .channel) {
                        destination = .channel
                        pickingChannel = true
                    }
                    destinationRow("New Task", selected: destination == .task) {
                        destination = .task
                        channelId = nil
                    }
                    destinationRow("New Lead", selected: destination == .lead) {
                        destination = .lead
                        channelId = nil
                    }
                }
                if photosNeedChatDestination {
                    Text("Photos attach to Ask Yamin and group chats. New Task and New Lead keep the text, and a note that photos were shared.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                if let problem {
                    Text(problem)
                        .font(.footnote)
                        .foregroundStyle(.red)
                }
            }
            .padding(16)
        }
    }

    private var channelLabel: String {
        if destination == .channel, let channelId, let match = channels.first(where: { $0.id == channelId }) {
            return match.name
        }
        if destination == .channel {
            return "Group chat"
        }
        return "A group chat"
    }

    private var preview: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let url = draft.url {
                Text(url)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
            }
            if let text = draft.text {
                Text(text)
                    .font(.body)
                    .lineLimit(4)
            }
            if !draft.previewPNGs.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 8) {
                        ForEach(Array(draft.previewPNGs.enumerated()), id: \.offset) { _, data in
                            if let image = UIImage(data: data) {
                                Image(uiImage: image)
                                    .resizable()
                                    .scaledToFill()
                                    .frame(width: 64, height: 64)
                                    .clipped()
                                    .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                            }
                        }
                    }
                }
            }
            if draft.url == nil && draft.text == nil && draft.previewPNGs.isEmpty {
                Text("Nothing Yamin can take from this share.")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12, style: .continuous))
    }

    private var channelList: some View {
        List {
            if channels.isEmpty {
                Button("Pick a group chat in Yamin") {
                    destination = .channel
                    channelId = nil
                    pickingChannel = false
                }
            } else {
                ForEach(channels) { channel in
                    Button {
                        destination = .channel
                        channelId = channel.id
                        pickingChannel = false
                    } label: {
                        HStack {
                            Text(channel.name)
                            Spacer()
                            if channelId == channel.id {
                                Image(systemName: "checkmark")
                            }
                        }
                    }
                }
                Button("Pick a group chat in Yamin") {
                    destination = .channel
                    channelId = nil
                    pickingChannel = false
                }
            }
        }
    }

    private func destinationRow(_ title: String, selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack {
                Text(title)
                    .foregroundStyle(.primary)
                Spacer()
                if selected {
                    Image(systemName: "checkmark")
                        .foregroundStyle(.tint)
                }
            }
            .padding(.vertical, 10)
            .padding(.horizontal, 12)
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        }
        .buttonStyle(.plain)
    }

    private func load() async {
        channels = ShareStore.appGroup()?.loadChannels() ?? []
        draft = await ShareIntake.load(from: extensionContext)
        loading = false
    }

    private func send() {
        sending = true
        problem = nil
        guard let store = ShareStore.appGroup() else {
            sending = false
            problem = "Yamin could not save this share. Open the app once, then try again."
            return
        }
        do {
            let shareID = UUID().uuidString
            var paths: [String] = []
            for (index, file) in draft.imageFiles.prefix(ShareAppGroup.maxImages).enumerated() {
                let ext = file.pathExtension.isEmpty ? "img" : file.pathExtension
                paths.append(try store.copyImage(from: file, shareID: shareID, filename: "image-\(index + 1).\(ext)"))
            }
            let payload = SharePayload(
                id: shareID,
                destination: destination,
                channelId: destination == .channel ? channelId : nil,
                url: draft.url,
                text: draft.text,
                note: note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : note,
                imagePaths: paths
            )
            try store.savePending(payload)
            ShareOpen.openMainApp(from: host, context: extensionContext)
            onFinish()
        } catch ShareStoreError.imageTooLarge {
            sending = false
            problem = "One of those photos is over 10 MB."
        } catch {
            sending = false
            problem = "Yamin could not save this share."
        }
    }
}
