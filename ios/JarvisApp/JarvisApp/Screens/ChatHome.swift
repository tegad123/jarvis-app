import SwiftUI
import JarvisKit

/// New-chat home from the chat-first mockup. A tapped suggestion is sent.
struct ChatHome: View {
    var name: String
    var approvalCount: Int
    var unreadCount: Int
    var followUpCount: Int
    var showInbox: Bool
    var showLeads: Bool
    @Binding var draft: String
    var onMenu: () -> Void
    var onCompose: () -> Void
    var onOpen: (NavID) -> Void
    var onSend: (String) -> Void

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

    private var needing: Int {
        (approvalCount > 0 ? 1 : 0) + (showInbox && unreadCount > 0 ? 1 : 0) + (showLeads && followUpCount > 0 ? 1 : 0)
    }

    private var subline: String {
        switch needing {
        case 0: return "Nothing needs you right now."
        case 1: return "One thing needs you today."
        default: return "\(needing == 2 ? "Two" : "\(needing)") things need you today."
        }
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

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Yamin", titleTracking: -0.17, onLeading: onMenu) {
                Button(action: onCompose) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 20, weight: .regular))
                        .foregroundStyle(Color.cfFg)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(JMPlainStyle())
                .accessibilityLabel("New chat")
            }
            VStack(spacing: 14) {
                Spacer(minLength: 0)
                CFIcon(name: .sparkle, size: 40)
                    .foregroundStyle(Color.cfFg)
                    .accessibilityHidden(true)
                Text(greeting)
                    .font(CFType.font(28, .semibold))
                    .tracking(-0.56)
                    .foregroundStyle(Color.cfFg)
                    .multilineTextAlignment(.center)
                Text(subline)
                    .font(CFType.font(16, .regular))
                    .foregroundStyle(Color.cfF2)
                    .multilineTextAlignment(.center)
                FlowLayout(spacing: 8, lineSpacing: 8) {
                    if approvalCount > 0 {
                        chip("\(approvalCount) approval\(approvalCount == 1 ? "" : "s")", dot: true) { onOpen(.approvals) }
                    }
                    if showInbox && unreadCount > 0 {
                        chip("\(unreadCount) unread", dot: true) { onOpen(.inbox) }
                    }
                    if showLeads && followUpCount > 0 {
                        chip("\(followUpCount) follow-up\(followUpCount == 1 ? "" : "s")", dot: false) { onOpen(.leads) }
                    }
                }
                .padding(.top, 6)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)

            VStack(spacing: 0) {
                ForEach(suggestions, id: \.1) { symbol, line in
                    Button {
                        onSend(line)
                    } label: {
                        HStack(spacing: 12) {
                            Image(systemName: symbol)
                                .font(.system(size: 18, weight: .regular))
                                .frame(width: 18, height: 18)
                            Text(line)
                                .font(CFType.font(15, .regular))
                                .multilineTextAlignment(.leading)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        .foregroundStyle(Color.cfF2)
                        .padding(.horizontal, 12)
                        .frame(minHeight: 48)
                        .overlay(alignment: .top) { Rectangle().fill(Color.cfBd).frame(height: 1) }
                    }
                    .buttonStyle(JMPlainStyle())
                }
            }
            .padding(.horizontal, 12)
            .padding(.bottom, 4)

            Composer(
                text: $draft,
                placeholder: "Ask anything",
                label: "Ask Yamin",
                fieldSize: 16,
                attachments: [],
                uploading: false,
                streaming: false,
                mentionables: [],
                onSubmit: onSend,
                onStop: {},
                onPick: { _ in },
                onProblem: { _ in },
                onRemove: { _ in }
            )
            .padding(.horizontal, 12)
            .padding(.top, 8)
            .padding(.bottom, 30)
        }
        .background(Color.cfBg.ignoresSafeArea())
    }

    private func chip(_ title: String, dot: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                if dot {
                    Circle().fill(Color.cfAc).frame(width: 7, height: 7)
                }
                Text(title)
                    .font(CFType.font(14, .medium))
                    .foregroundStyle(Color.cfFg)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 14)
            .frame(minHeight: 44)
            .overlay(Capsule().strokeBorder(Color.cfBd, lineWidth: 1))
        }
        .buttonStyle(JMPlainStyle())
    }
}

struct HomeChip: Identifiable {
    var id: NavID
    var title: String
    var icon: JarvisIcon
    var count: Int
    var action: () -> Void
}
