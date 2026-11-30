import SwiftUI
import JarvisKit

/// The signed-in home: a new chat. The menu, not a tab bar, reaches the
/// rest of the app. Counts on the chips are the server's, for this person.
struct ChatHome: View {
    var name: String
    var chips: [HomeChip]
    @Binding var draft: String
    var onSubmit: (String) -> Void

    private static let suggestions = [
        "Which emails need me today?",
        "What's on the calendar this week?",
        "Any warm leads I should chase?",
    ]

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

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: JM.Space.s2) {
                MenuButton()
                Text("Yamin")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(Color.jmFg)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .accessibilityAddTraits(.isHeader)
            }
            .padding(.horizontal, JM.Space.s2)
            .frame(minHeight: 56)

            ScrollView {
                VStack(alignment: .leading, spacing: JM.Space.s5) {
                    Text(greeting)
                        .font(.system(size: 28, weight: .semibold))
                        .foregroundStyle(Color.jmFg)
                        .fixedSize(horizontal: false, vertical: true)
                    Text("Ask about your leads, mail, or the day.")
                        .font(.system(size: 15))
                        .foregroundStyle(Color.jmFgSecondary)
                        .fixedSize(horizontal: false, vertical: true)

                    if !chips.isEmpty {
                        FlowLayout(spacing: JM.Space.s2, lineSpacing: JM.Space.s2) {
                            ForEach(chips) { chip in
                                Button(action: chip.action) {
                                    chipLabel(chip)
                                }
                                .buttonStyle(JMPlainStyle())
                            }
                        }
                    }

                    VStack(spacing: JM.Space.s2) {
                        ForEach(Self.suggestions, id: \.self) { line in
                            Button {
                                draft = line
                            } label: {
                                Text(line)
                                    .font(.system(size: 15))
                                    .foregroundStyle(Color.jmFg)
                                    .multilineTextAlignment(.leading)
                                    .fixedSize(horizontal: false, vertical: true)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.horizontal, JM.Space.s4)
                                    .padding(.vertical, JM.Space.s3)
                                    .background(Color.jmPanel, in: RoundedRectangle(cornerRadius: JM.Radius.lg, style: .continuous))
                            }
                            .buttonStyle(JMPlainStyle())
                        }
                    }
                }
                .padding(.horizontal, JM.Space.s4)
                .padding(.top, JM.Space.s6)
                .padding(.bottom, JM.Space.s4)
                .frame(maxWidth: JM.Size.chat, alignment: .leading)
                .frame(maxWidth: .infinity)
            }

            Composer(
                text: $draft,
                placeholder: "Ask Yamin…",
                label: "Message Yamin",
                attachments: [],
                uploading: false,
                streaming: false,
                mentionables: [],
                onSubmit: { text in
                    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !trimmed.isEmpty else { return }
                    draft = ""
                    onSubmit(trimmed)
                },
                onStop: {},
                onPick: { _ in },
                onProblem: { _ in },
                onRemove: { _ in }
            )
            .padding(.horizontal, JM.Space.s4)
            .padding(.top, JM.Space.s2)
            .padding(.bottom, JM.Space.s4)
        }
        .background(Color.jmBg.ignoresSafeArea())
    }

    private func chipLabel(_ chip: HomeChip) -> some View {
        HStack(spacing: JM.Space.s2) {
            Icon(chip.icon, size: 14)
            Text(chip.title)
                .font(.system(size: 14, weight: .medium))
                .fixedSize(horizontal: false, vertical: true)
            if chip.count > 0 {
                Text("\(chip.count)")
                    .font(.system(size: 12, weight: .semibold))
                    .monospacedDigit()
                    .fixedSize()
            }
        }
        .foregroundStyle(Color.jmFg)
        .padding(.horizontal, JM.Space.s3)
        .padding(.vertical, JM.Space.s2)
        .background(Color.jmPanel, in: Capsule())
        .overlay(Capsule().strokeBorder(Color.jmBorder, lineWidth: 1))
    }
}

struct HomeChip: Identifiable {
    var id: NavID
    var title: String
    var icon: JarvisIcon
    var count: Int
    var action: () -> Void
}
