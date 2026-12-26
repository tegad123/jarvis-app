import SwiftUI
import JarvisKit

/// Team channels: the same threads the initials drawer already loads.
/// Tapping a row opens that conversation. Owners and admins can create,
/// rename, move, and archive from here, as they can from the drawer.
struct ChannelsScreen: View {
    @Environment(\.jmMenu) private var menu
    @Environment(\.jmAsk) private var ask

    var sections: [HomeSection]
    var ungrouped: [ThreadItem]
    var loaded: Bool
    var error: String?
    var manager: Bool
    var hasCategories: Bool
    var collapsed: Set<String> = []
    var onToggleSection: ((String) -> Void)?
    var onOpen: (ThreadItem) -> Void
    var onNewChannel: () -> Void
    var onNewCategory: () -> Void
    var onEditCategory: (CategoryItem) -> Void
    var onRename: (ThreadItem) -> Void
    var onMove: (ThreadItem) -> Void
    var onArchive: (ThreadItem) -> Void

    @State private var search = ""

    private var query: String {
        search.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var anyChannel: Bool {
        !ungrouped.isEmpty || sections.contains { !$0.channels.isEmpty }
    }

    private var unreadCount: Int {
        (sections.flatMap(\.channels) + ungrouped).filter {
            $0.unread == true || ($0.mentions ?? 0) > 0
        }.count
    }

    private var subtitle: String {
        if !loaded { return "Loading…" }
        if let error, !error.isEmpty { return error }
        if unreadCount > 0 {
            return "\(unreadCount) unread"
        }
        let count = sections.reduce(0) { $0 + $1.channels.count } + ungrouped.count
        if count == 0 { return "Team conversations" }
        return count == 1 ? "1 channel" : "\(count) channels"
    }

    private func matches(_ text: String) -> Bool {
        query.isEmpty || text.localizedCaseInsensitiveContains(query)
    }

    private var lines: [HomeLine] {
        var lines: [HomeLine] = []
        for section in sections {
            let shown = section.channels.filter { matches($0.name) || matches(section.category.name) }
            if !query.isEmpty && shown.isEmpty && !matches(section.category.name) { continue }
            let key = section.category.categoryId
            lines.append(.heading(section.category.name, "cat-\(key)", section.category))
            if query.isEmpty && isShut(key) { continue }
            if shown.isEmpty {
                if query.isEmpty { lines.append(.note("empty-\(key)", "No channels yet.")) }
            } else {
                shown.forEach { lines.append(.channel($0)) }
            }
        }
        let loose = ungrouped.filter { matches($0.name) || matches("Channels") }
        if !query.isEmpty && loose.isEmpty && !matches("Channels") {
            return lines
        }
        if !loose.isEmpty || !anyChannel || manager {
            lines.append(.heading("Channels", "channels", nil))
            if query.isEmpty && isShut(ungroupedSectionID) && !loose.isEmpty { return lines }
            if !loose.isEmpty {
                loose.forEach { lines.append(.channel($0)) }
            } else if !anyChannel && query.isEmpty {
                let text = loaded ? (error ?? "When a new deal starts, Yamin opens a channel for it.") : "Loading…"
                lines.append(.note("empty-channels", text))
            }
        }
        return lines
    }

    private func isShut(_ id: String) -> Bool {
        onToggleSection != nil && collapsed.contains(id)
    }

    private func newInside(_ id: String) -> Int {
        let rows = id == ungroupedSectionID ? ungrouped : (sections.first { $0.id == id }?.channels ?? [])
        return rows.filter { $0.unread == true || ($0.mentions ?? 0) > 0 }.count
    }

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Channels", subtitle: subtitle, onLeading: { menu?() }) {
                HStack(spacing: 0) {
                    if manager {
                        CFIconButton(name: .plus, label: "New channel", action: onNewChannel)
                    }
                    CFIconButton(name: .sparkle, label: "Ask Yamin", size: 20, filled: true) { ask?("") }
                }
            }
            searchField
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 4) {
                    ForEach(lines) { line in
                        lineView(line)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 16)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(WarmEditorial.canvas.ignoresSafeArea())
    }

    private var searchField: some View {
        HStack(spacing: 8) {
            CFIcon(name: .search, size: 18)
                .foregroundStyle(WarmEditorial.taupeLight)
            TextField("Search channels", text: $search, prompt: Text("Search channels").foregroundColor(WarmEditorial.taupeLight))
                .font(WarmEditorial.sans(16))
                .foregroundStyle(WarmEditorial.ink)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
        }
        .padding(.horizontal, 14)
        .frame(height: 44)
        .background(WarmEditorial.surface, in: Capsule())
        .overlay(Capsule().strokeBorder(WarmEditorial.border, lineWidth: 1))
        .padding(.horizontal, 16)
        .padding(.bottom, 10)
    }

    @ViewBuilder
    private func lineView(_ line: HomeLine) -> some View {
        switch line {
        case .direct:
            EmptyView()
        case .heading(let label, _, let category):
            if let category {
                sectionHeading(label, id: category.categoryId) {
                    if manager {
                        JMButton(icon: .more, kind: .ghost, label: "Edit \(category.name)") {
                            onEditCategory(category)
                        }
                    }
                }
            } else {
                sectionHeading(label, id: ungroupedSectionID) {
                    if manager {
                        JMButton(icon: .plus, kind: .ghost, label: "New category", action: onNewCategory)
                    }
                }
            }
        case .channel(let thread):
            channelRow(thread)
        case .note(_, let text):
            Text(text)
                .font(WarmEditorial.sans(14))
                .foregroundStyle(WarmEditorial.taupe)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func sectionHeading<Trailing: View>(
        _ label: String, id: String, @ViewBuilder trailing: () -> Trailing
    ) -> some View {
        let shut = isShut(id)
        let fresh = shut ? newInside(id) : 0
        return HStack(spacing: 8) {
            Button {
                onToggleSection?(id)
            } label: {
                HStack(spacing: 8) {
                    if onToggleSection != nil {
                        Icon(.chevron, size: 14)
                            .foregroundStyle(WarmEditorial.taupe)
                            .rotationEffect(.degrees(shut ? 0 : 90))
                    }
                    Text(label)
                        .font(WarmEditorial.sans(15, weight: .semibold))
                        .foregroundStyle(WarmEditorial.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if fresh > 0 {
                        Text("\(fresh)")
                            .font(WarmEditorial.sans(12))
                            .foregroundStyle(WarmEditorial.taupe)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(JMPlainStyle())
            .disabled(onToggleSection == nil)
            .layoutPriority(1)
            .accessibilityAddTraits(.isHeader)
            .accessibilityValue(onToggleSection == nil ? "" : (shut ? "Collapsed" : "Expanded"))
            trailing()
        }
        .frame(minHeight: 44)
        .padding(.horizontal, 8)
        .padding(.top, 8)
    }

    @ViewBuilder
    private func channelRow(_ thread: ThreadItem) -> some View {
        if manager {
            ConversationRow(thread: thread, onTap: { onOpen(thread) })
                .contextMenu {
                    Button("Rename") { onRename(thread) }
                    if hasCategories {
                        Button("Move to category") { onMove(thread) }
                    }
                    Button("Archive") { onArchive(thread) }
                }
        } else {
            ConversationRow(thread: thread, onTap: { onOpen(thread) })
        }
    }
}
