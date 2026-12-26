import SwiftUI
import JarvisKit

/// New-chat home from the chat-first mockup. A tapped suggestion is sent.
struct ChatHome: View {
    @EnvironmentObject private var model: AppModel

    var name: String
    var approvalCount: Int
    var unreadCount: Int
    var followUpCount: Int
    var showInbox: Bool
    var showLeads: Bool
    @Binding var draft: String
    @Binding var pending: [AttachmentItem]
    /// The private Ask Yamin thread photos upload to. Nil until threads load.
    var directThreadID: String?
    var onMenu: () -> Void
    var onChannels: () -> Void
    var onCompose: () -> Void
    var onOpen: (NavID) -> Void
    var onSend: (String) -> Void

    @State private var uploading = false
    @State private var problem: String?

    private var greeting: String {
        let hour = Calendar.current.component(.hour, from: Date())
        let hello: String
        switch hour {
        case 5..<12: hello = "Good morning"
        case 12..<17: hello = "Good afternoon"
        default: hello = "Good evening"
        }
        let first = Wording.firstName(name)
        if first.isEmpty || name == "Signed in" { return hello }
        return "\(hello), \(first)"
    }

    /// SF Symbols that exist on iOS 17. The lead row is a paper plane, not the
    /// compose pencil: that pencil is the new-chat control.
    private var suggestions: [(String, String)] {
        [
            ("envelope", "Which emails need me today?"),
            ("calendar", "What's on my calendar this week?"),
            ("paperplane", "Draft a follow-up to my newest lead"),
        ]
    }

    private var todayLine: String? {
        var parts: [String] = []
        if approvalCount > 0 {
            parts.append("\(approvalCount) approval\(approvalCount == 1 ? "" : "s") waiting")
        }
        if showLeads && followUpCount > 0 {
            parts.append("\(followUpCount) follow-up\(followUpCount == 1 ? "" : "s") due")
        }
        if showInbox && unreadCount > 0 {
            parts.append("\(unreadCount) unread")
        }
        return parts.isEmpty ? nil : parts.joined(separator: "  ·  ")
    }

    private func openToday() {
        if approvalCount > 0 { onOpen(.approvals) }
        else if showLeads && followUpCount > 0 { onOpen(.leads) }
        else if showInbox && unreadCount > 0 { onOpen(.inbox) }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 0) {
                WarmAvatarButton(action: onMenu)
                Spacer(minLength: 0)
                WarmTeamTag(title: WarmEditorial.teamTag(host: model.client.origin?.host), action: onChannels)
                Button(action: onCompose) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 18, weight: .regular))
                        .foregroundStyle(WarmEditorial.ink)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(JMPlainStyle())
                .accessibilityLabel("New chat")
            }
            .padding(.horizontal, 12)
            .padding(.top, 2)

            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    Text(greeting)
                        .font(WarmEditorial.serif(31))
                        .tracking(-0.62)
                        .foregroundStyle(WarmEditorial.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                    if let todayLine {
                        Button(action: openToday) {
                            HStack(spacing: 12) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("TODAY")
                                        .font(WarmEditorial.sans(11, weight: .medium))
                                        .tracking(0.7)
                                        .foregroundStyle(WarmEditorial.blue)
                                    Text(todayLine)
                                        .font(WarmEditorial.sans(13))
                                        .foregroundStyle(WarmEditorial.ink)
                                        .fixedSize(horizontal: false, vertical: true)
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                                Image(systemName: "chevron.right")
                                    .font(.system(size: 13, weight: .medium))
                                    .foregroundStyle(WarmEditorial.taupeLight)
                            }
                            .padding(.horizontal, 16)
                            .padding(.vertical, 12)
                            .warmCard(radius: 18)
                        }
                        .buttonStyle(JMPlainStyle())
                    }
                    VStack(spacing: 0) {
                        ForEach(suggestions, id: \.1) { symbol, line in
                            Button {
                                onSend(line)
                            } label: {
                                HStack(spacing: 12) {
                                    Image(systemName: symbol)
                                        .font(.system(size: 16, weight: .regular))
                                        .foregroundStyle(WarmEditorial.blue)
                                        .frame(width: 18, height: 18)
                                    Text(line)
                                        .font(WarmEditorial.sans(15))
                                        .foregroundStyle(WarmEditorial.taupe)
                                        .multilineTextAlignment(.leading)
                                        .fixedSize(horizontal: false, vertical: true)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                }
                                .padding(.horizontal, 14)
                                .frame(minHeight: 48)
                            }
                            .buttonStyle(JMPlainStyle())
                            .disabled(uploading)
                        }
                    }
                    .warmCard(radius: 16)
                }
                .padding(.horizontal, 20)
                .padding(.top, 8)
                .padding(.bottom, 12)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollDismissesKeyboard(.interactively)

            Composer(
                text: $draft,
                placeholder: "Ask Yamin...",
                label: "Ask Yamin",
                fieldSize: 16,
                attachments: pending,
                uploading: uploading,
                streaming: false,
                mentionables: [],
                problem: problem,
                onSubmit: { text in
                    problem = nil
                    onSend(text)
                },
                onStop: {},
                onPick: { file in Task { await upload(file) } },
                onProblem: { problem = $0 },
                onRemove: { removed in pending.removeAll { $0.id == removed.id } }
            )
            .padding(.horizontal, 16)
            .padding(.top, 4)
            .padding(.bottom, 8)
        }
        .background(WarmEditorial.canvas.ignoresSafeArea())
    }

    private func upload(_ file: PickedFile) async {
        problem = nil
        guard let threadID = directThreadID, !threadID.isEmpty else {
            problem = ChatPhoto.loadingMessage
            return
        }
        uploading = true
        defer { uploading = false }
        do {
            let stored = try await model.client.uploadAttachment(
                threadID: threadID, filename: file.filename, mime: file.mime, data: file.data)
            pending.append(stored)
        } catch {
            if let words = model.words(for: error, fallback: "\(file.filename) could not be uploaded.") {
                problem = words
            }
        }
    }
}

struct HomeChip: Identifiable {
    var id: NavID
    var title: String
    var icon: JarvisIcon
    var count: Int
    var action: () -> Void
}
