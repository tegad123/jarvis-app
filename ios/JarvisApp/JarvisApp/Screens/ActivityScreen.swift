import SwiftUI
import JarvisKit

/// Activity: today's summary and what Yamin has done, newest first.
/// Follows frontend/src/screens/Feed.tsx.
struct ActivityScreen: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.jmMenu) private var menu
    @Environment(\.jmAsk) private var ask

    private static let pageSize = 50

    @State private var events: [FeedEvent]?
    @State private var summary: FeedSummary?
    @State private var summaryLoaded = false
    @State private var problem: LoadProblem?
    @State private var chip = "all"
    @State private var exhausted = false
    @State private var loadingMore = false

    private var all: [FeedEvent] { events ?? [] }

    private var choices: [CFChoice] {
        var rows = [CFChoice(id: "all", title: "All"), CFChoice(id: "needs", title: "Needs you")]
        if all.contains(where: { $0.kind.lowercased().contains("email") }) {
            rows.append(CFChoice(id: "email", title: "Email"))
        }
        if all.contains(where: { $0.kind.lowercased().contains("task") }) {
            rows.append(CFChoice(id: "tasks", title: "Tasks"))
        }
        for skill in Set(all.map(\.skill)).sorted() where !skill.isEmpty {
            rows.append(CFChoice(id: "skill:\(skill)", title: skill))
        }
        return rows
    }

    private var visible: [FeedEvent] {
        all.filter { event in
            switch chip {
            case "all": return true
            case "needs": return KindStyle.of(event.kind).semantic.needsYou
            case "email": return event.kind.lowercased().contains("email")
            case "tasks": return event.kind.lowercased().contains("task")
            default:
                if chip.hasPrefix("skill:") { return event.skill == String(chip.dropFirst(6)) }
                return true
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Activity", onLeading: { menu?() }) {
                CFIconButton(name: .sparkle, label: "Ask Yamin", size: 20, filled: true) { ask?("") }
            }
            ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if summaryLoaded {
                    let day = summary.map { DaySummary(counts: $0.counts) }
                    CFTodayCard(
                        handled: day?.todayCount ?? 0,
                        waiting: day?.needsYouCount ?? 0,
                        counts: summary?.counts ?? [:],
                        unavailable: day == nil)
                        .padding(.horizontal, 16)
                        .padding(.top, 12)
                }

                if let problem {
                    ErrorState(
                        label: "Feed unavailable", message: problem.message, detail: problem.detail,
                        stale: !all.isEmpty, onRetry: { Task { await load() } })
                }

                if all.count > 0 {
                    CFChipRow(choices: choices, selected: chip) { chip = $0 }
                }

                if events == nil && problem == nil {
                    LoadingLine()
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, JM.Space.s8)
                } else if visible.isEmpty && problem == nil {
                    EmptyState(icon: .activity, text: "Yamin is watching. Nothing needs you right now.")
                } else {
                    ForEach(visible) { event in
                        ActivityRow(event: event)
                            .padding(.horizontal, 16)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .onAppear {
                                if event.id == visible.last?.id { Task { await loadOlder() } }
                            }
                    }
                    if loadingMore {
                        LoadingLine().frame(maxWidth: .infinity)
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
                try? await Task.sleep(nanoseconds: 15_000_000_000)
            }
        }
    }

    /// The newest page, merged in front of older pages already loaded.
    /// A summary that fails never blanks the list.
    private func load() async {
        async let feed = model.client.feed(limit: Self.pageSize)
        async let today = model.client.feedSummary(timeZone: JarvisFormat.timeZone.identifier)
        do {
            let newest = try await feed
            if Task.isCancelled {
                _ = try? await today
                return
            }
            if let floor = newest.last?.ts {
                let older = (events ?? []).filter { $0.ts < floor }
                events = Self.deduped(newest + older)
            } else {
                events = newest
            }
            if newest.count < Self.pageSize { exhausted = true }
            problem = nil
        } catch {
            _ = try? await today
            // What is already on screen stays there.
            problem = model.problem(
                for: error, message: "Yamin could not read the activity feed.",
                offline: "Can't reach Yamin right now.")
            return
        }
        do {
            summary = try await today
        } catch {
            // A 401 here means the session is gone for the feed too.
            _ = model.problem(for: error, message: "")
            summary = nil
        }
        summaryLoaded = true
    }

    /// The next older page. The poll above does not throw these away.
    private func loadOlder() async {
        guard !exhausted, !loadingMore, let oldest = events?.last?.ts else { return }
        loadingMore = true
        defer { loadingMore = false }
        do {
            let page = try await model.client.feed(limit: Self.pageSize, before: oldest)
            guard !Task.isCancelled else { return }
            if page.isEmpty || page.count < Self.pageSize { exhausted = true }
            events = Self.deduped((events ?? []) + page)
        } catch {
            guard !Task.isCancelled else { return }
            problem = model.problem(for: error, message: "Yamin could not read earlier activity.")
        }
    }

    private static func deduped(_ rows: [FeedEvent]) -> [FeedEvent] {
        var seen = Set<String>()
        return rows.filter { seen.insert($0.id).inserted }
    }
}

// MARK: - ActivityRow (jm/ActivityRow)

struct ActivityRow: View {
    var event: FeedEvent
    @State private var open = false

    private var style: KindStyle { KindStyle.of(event.kind) }

    private var mark: (CFIcon.Name, Color) {
        let kind = event.kind.lowercased()
        if kind.contains("email") { return (.mail, .cfF2) }
        if kind.contains("calendar") { return (.calendar, .cfF2) }
        if kind.contains("task") && (kind.contains("created") || style.semantic == .success) { return (.tasks, .cfOk) }
        if kind.contains("stale") || kind.contains("quiet") || style.semantic == .warning || style.semantic == .alert {
            return (.warning, .cfWn)
        }
        if style.semantic == .success || kind.contains("sent") || kind.contains("digest") || kind.contains("completed") {
            return (.checkCircle, .cfOk)
        }
        return (.checkCircle, .cfFg)
    }

    private var meta: String {
        [style.word, event.skill, JarvisTime.relative(event.ts)].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    var body: some View {
        let detail = event.detail ?? ""
        HStack(alignment: .top, spacing: 12) {
            VStack(spacing: 0) {
                CFIcon(name: mark.0, size: 16)
                    .foregroundStyle(mark.1)
                    .frame(width: 30, height: 30)
                    .background(Color.cfSf, in: Circle())
                Rectangle().fill(Color.cfBd).frame(width: 1).frame(maxHeight: .infinity)
            }
            .frame(width: 30)
            VStack(alignment: .leading, spacing: 3) {
                Text(FeedWording.headline(event))
                    .font(CFType.font(15, .regular))
                    .foregroundStyle(Color.cfFg)
                    .fixedSize(horizontal: false, vertical: true)
                Text(meta)
                    .font(CFType.font(13, .regular))
                    .foregroundStyle(Color.cfF2)
                    .accessibilityLabel(JarvisTime.absolute(event.ts))
                if !detail.isEmpty {
                    Disclose(open: open, label: open ? "Less" : "Details") { open.toggle() }
                    if open {
                        Text(detail)
                            .font(CFType.font(13, .regular))
                            .foregroundStyle(Color.cfF2)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .padding(.top, 4)
            .padding(.bottom, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// Today's counts from the feed summary. The three figures are the day's
/// email, approval, and task-created totals, not a fixed sample.
private struct CFTodayCard: View {
    var handled: Int
    var waiting: Int
    var counts: [String: Int]
    var unavailable: Bool

    private var sentence: String {
        if unavailable { return "Summary unavailable." }
        if handled == 0 { return "Nothing yet today." }
        let things = handled == 1 ? "thing" : "things"
        let are = waiting == 1 ? "is" : "are"
        return "Yamin handled \(handled) \(things). \(waiting) \(are) waiting on you."
    }

    private var stats: [(String, Int)] {
        func sum(_ match: (String) -> Bool) -> Int {
            counts.reduce(0) { $0 + (match($1.key.lowercased()) ? $1.value : 0) }
        }
        return [
            ("emails read", sum { $0.contains("email") }),
            ("drafts made", sum { $0.contains("approval") || $0.contains("draft") }),
            ("tasks created", sum { $0 == "task.created" || $0.contains("task.created") }),
        ]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Today")
                .font(CFType.font(13, .semibold))
                .foregroundStyle(Color.cfF2)
            Text(sentence)
                .font(CFType.font(20, .semibold))
                .tracking(-0.2)
                .foregroundStyle(Color.cfFg)
                .fixedSize(horizontal: false, vertical: true)
            if !unavailable && handled > 0 {
                HStack(alignment: .top, spacing: 8) {
                    ForEach(stats, id: \.0) { label, count in
                        VStack(alignment: .leading, spacing: 2) {
                            Text("\(count)")
                                .font(CFType.font(22, .semibold))
                                .monospacedDigit()
                                .foregroundStyle(Color.cfFg)
                            Text(label)
                                .font(CFType.font(13, .regular))
                                .foregroundStyle(Color.cfF2)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

/// The "Details" toggle under a row.
struct Disclose: View {
    var open: Bool
    var label: String
    var action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: JM.Space.s1) {
                Icon(.chevron, size: 14)
                    .rotationEffect(.degrees(open ? 90 : 0))
                    .animation(JM.Motion.easeOut(JM.Motion.press), value: open)
                Text(label).jmText(.caption)
            }
            .foregroundStyle(Color.jmFgSecondary)
            .padding(.vertical, 2)
            .padding(.trailing, JM.Space.s1)
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityValue(open ? "Expanded" : "Collapsed")
    }
}
