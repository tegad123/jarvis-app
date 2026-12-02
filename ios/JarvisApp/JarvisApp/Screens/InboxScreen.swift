import SwiftUI
import JarvisKit

/// The log of Jarvis's own inbox. Follows frontend/src/screens/Inbox.tsx.
/// The server answers owners and admins only; this draws what it returns.
struct InboxScreen: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.jmMenu) private var menu
    @Environment(\.jmAsk) private var ask
    @Environment(\.jmOpenNav) private var openNav

    @State private var data: InboxResponse?
    @State private var problem: LoadProblem?
    @State private var unreadOnly = false

    private var messages: [InboxMessage] {
        let all = data?.messages ?? []
        return unreadOnly ? all.filter { $0.unread == true } : all
    }

    private var subtitle: String {
        guard let mailbox = data?.mailbox, !mailbox.isEmpty else { return "Mail sent to Yamin" }
        let waiting = data?.waiting ?? 0
        return waiting > 0 ? "\(mailbox) · \(waiting) unread" : mailbox
    }

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Inbox", subtitle: subtitle, onLeading: { menu?() }) {
                CFIconButton(name: .sparkle, label: "Ask Yamin", size: 20, filled: true) { ask?("") }
            }
            ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
            CFSegment(options: ["All", "Unread"], selected: unreadOnly ? "Unread" : "All") { choice in
                unreadOnly = choice == "Unread"
            }
            .padding(.horizontal, 16)
            .padding(.top, 12)
            .padding(.bottom, 4)
            if let problem {
                ErrorState(
                    label: "Inbox unavailable", message: problem.message, detail: problem.detail,
                    stale: !messages.isEmpty, onRetry: { Task { await load() } })
            }

            if let data, data.needsConnect {
                EmptyState(
                    icon: .inbox,
                    text: data.notice ?? "Yamin's mailbox is not connected, so this list is empty.",
                    actionLabel: "Connect Yamin's mailbox", actionPrimary: true,
                    action: {
                        if let url = model.client.webURL("/api/google/assistant/connect/start") {
                            Platform.open(url)
                        }
                    })
            }

            if let data, data.status == "unavailable", problem == nil {
                EmptyState(icon: .inbox, text: data.notice ?? "Yamin could not read the inbox just now.")
            }

            if let data, data.status == "connected", messages.isEmpty, problem == nil {
                EmptyState(icon: .inbox, text: "Nothing is in Yamin's inbox.")
            }

            if !messages.isEmpty {
                ForEach(Array(messages.enumerated()), id: \.element.id) { index, message in
                    InboxRow(message: message, onDraft: { openNav?(.approvals) })
                        .padding(.horizontal, 16)
                        .padding(.vertical, 14)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .bottom) {
                            Rectangle().fill(Color.cfBd).frame(height: 1)
                        }
                }
            }
            }
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Color.cfBg.ignoresSafeArea())
        .task {
            while !Task.isCancelled {
                await load()
                try? await Task.sleep(nanoseconds: 30_000_000_000)
            }
        }
    }

    private func load() async {
        do {
            let next = try await model.client.inbox()
            guard !Task.isCancelled else { return }
            data = next
            problem = nil
        } catch {
            guard !Task.isCancelled else { return }
            problem = model.problem(for: error, message: "Yamin could not read the inbox.")
        }
    }
}

private struct InboxRow: View {
    var message: InboxMessage
    var onDraft: () -> Void = {}

    private var unread: Bool { message.unread == true }
    private var filed: Bool {
        (message.handling ?? "").lowercased().hasPrefix("filed")
    }

    var body: some View {
        let when = JarvisTime.relative(message.date)
        HStack(alignment: .top, spacing: 10) {
            Group {
                if unread {
                    Circle()
                        .fill(Color.cfAc)
                        .frame(width: 8, height: 8)
                        .padding(.top, 7)
                        .accessibilityLabel("Unread")
                } else {
                    Color.clear.frame(width: 8, height: 8)
                }
            }
            .frame(width: 8)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 8) {
                    Text((message.from ?? "").isEmpty ? "Unknown sender" : (message.from ?? ""))
                        .font(CFType.font(16, unread ? .bold : .medium))
                        .foregroundStyle(Color.cfFg)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    if !when.isEmpty {
                        Text(when)
                            .font(CFType.font(13, .regular))
                            .monospacedDigit()
                            .foregroundStyle(Color.cfF3)
                            .fixedSize()
                            .accessibilityLabel(JarvisTime.absolute(message.date))
                    }
                }
                Text(message.subject ?? "")
                    .font(CFType.font(15, .regular))
                    .foregroundStyle(Color.cfFg)
                    .lineLimit(1)
                if let snippet = message.snippet, !snippet.isEmpty {
                    Text(snippet)
                        .font(CFType.font(14, .regular))
                        .foregroundStyle(Color.cfF2)
                        .lineLimit(2)
                }
                if let handling = message.handling, !handling.isEmpty {
                    if filed {
                        HStack(spacing: 6) {
                            CFIcon(name: .folder, size: 14)
                            Text(handling)
                                .font(CFType.font(13, .regular))
                                .lineLimit(1)
                        }
                        .foregroundStyle(Color.cfF2)
                        .padding(.horizontal, 10)
                        .frame(height: 28)
                        .background(Color.cfSf, in: Capsule())
                        .padding(.top, 4)
                    } else {
                        Button(action: onDraft) {
                            HStack(spacing: 6) {
                                CFIcon(name: .sparkle, size: 15)
                                Text(handling)
                                    .font(CFType.font(14, .medium))
                                    .multilineTextAlignment(.leading)
                            }
                            .foregroundStyle(Color.cfFg)
                            .frame(minHeight: 32, alignment: .leading)
                        }
                        .buttonStyle(JMPlainStyle())
                        .padding(.top, 4)
                    }
                }
            }
        }
    }
}
