import SwiftUI
import JarvisKit

/// Tasks this person may see. Private texts and personal mail stay with the
/// source owner unless the task is assigned here. The list is one page at a
/// time. What each role may do is enforced by the API. Follows
/// frontend/src/screens/Tasks.tsx.
struct TasksScreen: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.jmMenu) private var menu
    @Environment(\.jmAsk) private var ask

    var people: [PersonChoice]

    private static let pageSize = 40

    @State private var data: TasksResponse?
    @State private var problem: LoadProblem?
    @State private var busy = false
    @State private var loadingMore = false
    @State private var generation = 0
    @State private var composing: Bool
    @State private var segment = "Open"
    @State private var inProgress = false
    @State private var filtersOpen = false
    @State private var priorityFilter: String?
    @State private var assigneeFilter: String?
    @State private var quietFilter: String?
    @State private var deleted: [TaskItem]?
    @State private var justDeleted: TaskItem?

    @State private var newTitle = ""
    @State private var newAssignee = ""
    @State private var newPriority = "medium"
    @State private var newDeadline = ""

    /// Previews open with the new-task form showing. A share can open it
    /// already filled in.
    init(people: [PersonChoice], composing: Bool = false, openingTitle: String = "") {
        self.people = people
        _composing = State(initialValue: composing || !openingTitle.isEmpty)
        _newTitle = State(initialValue: openingTitle)
    }

    private var store: Bool { data?.source == "store" }
    private var canWrite: Bool { store && model.personKey != nil }
    private var canManage: Bool { canWrite && (model.isManager || data?.board?.teamEdits == true) }
    private var showingDeleted: Bool { segment == "Deleted" && !inProgress }

    /// Owner and admins delete any task they can see; a member only one they added.
    private func canDelete(_ task: TaskItem) -> Bool {
        canWrite && (model.isManager || (task.createdBy != nil && task.createdBy == model.personKey))
    }

    private var roster: [SelectOption] {
        people.map { SelectOption(value: $0.personKey, label: $0.name.isEmpty ? $0.personKey : $0.name) }
    }

    /// Everyone with a visible task. The server counts the whole list, not this page.
    private var assignees: [SelectOption] {
        if let remote = data?.assignees {
            return remote.map { SelectOption(value: $0.personKey, label: $0.name.isEmpty ? $0.personKey : $0.name) }
        }
        var seen: [SelectOption] = []
        for task in data?.tasks ?? [] {
            guard let key = task.assignee, !key.isEmpty, !seen.contains(where: { $0.value == key }) else { continue }
            let name = task.assigneeName ?? ""
            seen.append(SelectOption(value: key, label: name.isEmpty ? key : name))
        }
        return seen
    }

    /// The page, then the tab. Open drops done tasks even when a response
    /// still contains them.
    private var visible: [TaskItem] {
        (data?.tasks ?? []).filter { task in
            let status = task.status ?? "open"
            if inProgress { return status == "in_progress" }
            switch segment {
            case "Done": return status == "done"
            case "All": return status != "archived"
            default: return status != "done" && status != "archived"
            }
        }
    }

    /// Open means not done: open and in progress, including gone quiet.
    /// The server pages that set, so a page is not full of hidden done rows.
    private var statusQuery: String? {
        if inProgress { return "in_progress" }
        switch segment {
        case "Done": return "done"
        case "All": return nil
        default: return "open,in_progress"
        }
    }

    private var queryKey: String {
        "\(segment)|\(statusQuery ?? "")|\(priorityFilter ?? "")|\(assigneeFilter ?? "")|\(quietFilter ?? "")"
    }

    private var filtered: Bool {
        inProgress || segment == "Done" || priorityFilter != nil || assigneeFilter != nil || quietFilter != nil
    }

    private static let elsewhere = "Tasks for this tenant live in the assistant’s own list."

    private var subtitle: String {
        guard let data else { return "What the team is working on" }
        if data.source != "store" { return data.notice ?? Self.elsewhere }
        if data.bodiesVisible == false { return "Structure only — task details are hidden for operator access." }
        let open = (data.counts?.open ?? 0) + (data.counts?.inProgress ?? 0)
        return "\(open) open · \(data.counts?.stale ?? 0) gone quiet"
    }

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Tasks", subtitle: subtitle, onLeading: { menu?() }) {
                if canWrite {
                    CFIconButton(name: .plus, label: "New task") { composing = true }
                        .disabled(busy)
                } else {
                    Color.clear.frame(width: 44, height: 44)
                }
            }
            ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if composing {
                    quickAdd.padding(.horizontal, 16).padding(.bottom, 8)
                }

                if let problem {
                    ErrorState(
                        label: "Tasks unavailable", message: problem.message, detail: problem.detail,
                        stale: !(data?.tasks ?? []).isEmpty, onRetry: { Task { await reload() } })
                }

                if store {
                    HStack(spacing: 8) {
                        CFSegment(options: canWrite ? ["Open", "Done", "All", "Deleted"] : ["Open", "Done", "All"],
                                  selected: inProgress ? "" : segment) { choice in
                            inProgress = false
                            segment = choice
                        }
                        Button {
                            filtersOpen.toggle()
                        } label: {
                            CFIcon(name: .filters, size: 20)
                                .foregroundStyle(Color.cfFg)
                                .frame(width: 44, height: 44)
                                .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 22, style: .continuous))
                        }
                        .buttonStyle(JMPlainStyle())
                        .accessibilityLabel("Filters")
                        .accessibilityAddTraits(filtersOpen ? .isSelected : [])
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    if filtersOpen {
                        VStack(alignment: .leading, spacing: JM.Space.s2) {
                            FilterChips(
                                label: "Show",
                                options: [SelectOption(value: "in_progress", label: "In progress")],
                                active: inProgress ? "in_progress" : nil,
                                hideAll: true
                            ) { choice in
                                inProgress = choice != nil
                            }
                            FilterChips(
                                label: "Level",
                                options: ["high", "medium", "low"].map { SelectOption(value: $0, label: TaskWording.priorityLabel($0)) },
                                active: priorityFilter
                            ) { priorityFilter = $0 }
                            if !assignees.isEmpty {
                                FilterChips(label: "Who", options: assignees, active: assigneeFilter) { assigneeFilter = $0 }
                            }
                            if (data?.counts?.stale ?? 0) > 0 {
                                FilterChips(
                                    label: "Quiet", options: [SelectOption(value: "stale", label: "Gone quiet")],
                                    active: quietFilter
                                ) { quietFilter = $0 }
                            }
                        }
                        .padding(.horizontal, 16)
                        .padding(.bottom, 8)
                    }
                }

                if let gone = justDeleted {
                    HStack(spacing: JM.Space.s2) {
                        Text("Deleted “\(gone.title)”.")
                            .font(CFType.font(14, .regular))
                            .foregroundStyle(Color.cfFg)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        JMButton("Restore", kind: .secondary, size: .sm) {
                            justDeleted = nil
                            Task { await mutate { try await model.client.restoreTask(id: gone.taskId) } }
                        }
                        JMButton("Dismiss", kind: .ghost, size: .sm) { justDeleted = nil }
                    }
                    .disabled(busy)
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                    .accessibilityElement(children: .contain)
                }

                if showingDeleted {
                    deletedList
                } else if data == nil && problem == nil {
                    LoadingLine()
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, JM.Space.s8)
                } else if let data, data.source != "store" {
                    EmptyState(icon: .tasks, text: data.notice ?? Self.elsewhere)
                } else if visible.isEmpty && problem == nil {
                    EmptyState(icon: .tasks, text: filtered ? "No tasks match those filters." : "Nothing on the list yet.")
                } else {
                    ForEach(Array(visible.enumerated()), id: \.element.id) { index, task in
                        TaskRow(
                            task: task,
                            canStatus: canWrite && (canManage || (task.assignee != nil && task.assignee == model.personKey)),
                            canManage: canManage,
                            people: roster,
                            busy: busy,
                            onStatus: { next in
                                Task { await mutate { try await model.client.setTaskStatus(id: task.taskId, status: next) } }
                            },
                            onAssign: { person in
                                Task { await mutate { try await model.client.assignTask(id: task.taskId, assignee: person) } }
                            },
                            onArchive: {
                                Task { await mutate { try await model.client.archiveTask(id: task.taskId) } }
                            },
                            calendarEnabled: data?.board?.calendar == true,
                            onPriority: { next in
                                Task { await mutate { try await model.client.setTaskPriority(id: task.taskId, priority: next) } }
                            },
                            onCalendar: { on in
                                Task { await mutate { try await model.client.setTaskCalendar(id: task.taskId, on: on) } }
                            },
                            canDelete: canDelete(task),
                            onDelete: {
                                Task {
                                    await mutate {
                                        try await model.client.deleteTask(id: task.taskId)
                                        justDeleted = task
                                    }
                                }
                            })
                            .padding(.leading, 8)
                            .padding(.trailing, 12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .warmCard(radius: 16)
                            .padding(.horizontal, 16)
                            .padding(.bottom, 10)
                            .onAppear {
                                if task.id == visible.last?.id {
                                    Task { await loadMore() }
                                }
                            }
                    }
                    if loadingMore {
                        LoadingLine().frame(maxWidth: .infinity)
                    }
                }
            }
            .padding(.bottom, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollDismissesKeyboard(.interactively)
            if canWrite {
                Button {
                    ask?("Add a task: ")
                } label: {
                    HStack(spacing: 8) {
                        CFIcon(name: .sparkle, size: 18)
                        Text("Ask Yamin to add a task")
                            .font(CFType.font(16, .regular))
                    }
                    .foregroundStyle(Color.cfF3)
                    .padding(.horizontal, 20)
                    .frame(maxWidth: .infinity)
                    .frame(height: 56)
                    .background(Color.cfSf, in: Capsule())
                    .overlay(Capsule().strokeBorder(Color.cfBd, lineWidth: 1))
                }
                .buttonStyle(JMPlainStyle())
                .padding(.horizontal, 16)
                .padding(.top, 8)
                .padding(.bottom, 16)
            }
        }
        .background(Color.cfBg.ignoresSafeArea())
        .task(id: queryKey) {
            try? await Task.sleep(nanoseconds: 200_000_000)
            guard !Task.isCancelled else { return }
            await reload()
        }
    }

    @ViewBuilder
    private var deletedList: some View {
        Text(model.isManager ? "Tasks anyone on the team deleted. Restoring puts a task back where it was."
                             : "Tasks you deleted. Restoring puts a task back where it was.")
            .font(CFType.font(13, .regular))
            .foregroundStyle(Color.cfF2)
            .padding(.horizontal, 16)
            .padding(.bottom, 8)
        if let deleted {
            if deleted.isEmpty {
                EmptyState(icon: .tasks, text: "Nothing deleted.")
            } else {
                ForEach(deleted) { task in
                    HStack(spacing: JM.Space.s2) {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(task.title)
                                .font(CFType.font(16, .medium))
                                .foregroundStyle(Color.cfFg)
                                .lineLimit(2)
                            Text("Deleted by \(task.deletedByName ?? task.deletedBy ?? "someone")")
                                .font(CFType.font(13, .regular))
                                .foregroundStyle(Color.cfF2)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        JMButton("Restore", kind: .secondary, size: .sm) {
                            Task { await mutate { try await model.client.restoreTask(id: task.taskId) } }
                        }
                        .disabled(busy)
                    }
                    .padding(.vertical, 10)
                    .padding(.horizontal, 16)
                    .overlay(alignment: .bottom) { Rectangle().fill(Color.cfBd).frame(height: 1) }
                }
            }
        } else {
            LoadingLine().frame(maxWidth: .infinity).padding(.vertical, JM.Space.s8)
        }
    }

    private var quickAdd: some View {
        JMCard {
            JMField("What needs doing", text: $newTitle, onSubmit: add)
                .accessibilityLabel("New task")
            FlowLayout(spacing: JM.Space.s2, lineSpacing: JM.Space.s2) {
                JMSelect(
                    label: "Assignee", value: newAssignee,
                    options: [SelectOption(value: "", label: "Unassigned")] + roster,
                    onChange: { newAssignee = $0 })
                JMSelect(
                    label: "Priority", value: newPriority,
                    options: ["high", "medium", "low"].map { SelectOption(value: $0, label: TaskWording.priorityLabel($0)) },
                    onChange: { newPriority = $0 })
                JMDateField(label: "Deadline", day: $newDeadline)
            }
            HStack(spacing: JM.Space.s2) {
                JMButton("Add", kind: .primary, action: add)
                    .disabled(busy || newTitle.trimmingCharacters(in: .whitespaces).isEmpty)
                JMButton("Cancel", kind: .ghost) {
                    composing = false
                    newTitle = ""
                }
            }
        }
    }

    private func add() {
        let title = newTitle.trimmingCharacters(in: .whitespaces)
        if title.isEmpty { return }
        let assignee = newAssignee.isEmpty ? nil : newAssignee
        let priority = newPriority
        let deadline = newDeadline.isEmpty ? nil : newDeadline
        composing = false
        newTitle = ""
        newAssignee = ""
        newPriority = "medium"
        newDeadline = ""
        Task {
            await mutate {
                try await model.client.createTask(title: title, assignee: assignee, priority: priority, deadline: deadline)
            }
        }
    }

    private func fetch(cursor: String?) async throws -> TasksResponse {
        try await model.client.tasksResponse(
            limit: Self.pageSize, cursor: cursor, status: statusQuery, priority: priorityFilter,
            assignee: assigneeFilter, stale: quietFilter == nil ? nil : true)
    }

    private func reload() async {
        if showingDeleted {
            do {
                deleted = try await model.client.deletedTasks()
                problem = nil
            } catch {
                if let words = model.words(for: error, fallback: "Could not load recently deleted tasks.") {
                    problem = LoadProblem(message: words, detail: nil)
                }
            }
            return
        }
        generation += 1
        let gen = generation
        do {
            let page = try await fetch(cursor: nil)
            guard gen == generation, !Task.isCancelled else { return }
            data = page
            problem = nil
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            if let words = model.words(for: error, fallback: "Could not load tasks.") {
                problem = LoadProblem(message: words, detail: nil)
            }
        }
    }

    /// The next page, appended. Leaving the screen cancels this with the view's task.
    private func loadMore() async {
        guard let cursor = data?.nextCursor, !cursor.isEmpty, !loadingMore else { return }
        loadingMore = true
        defer { loadingMore = false }
        let gen = generation
        do {
            let page = try await fetch(cursor: cursor)
            guard gen == generation, !Task.isCancelled else { return }
            guard var merged = data else { return }
            let have = Set(merged.tasks.map(\.id))
            let kept = page.counts ?? merged.counts
            merged.tasks.append(contentsOf: page.tasks.filter { !have.contains($0.id) })
            merged.nextCursor = page.nextCursor
            merged.counts = kept
            data = merged
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            if let words = model.words(for: error, fallback: "Could not load more tasks.") {
                problem = LoadProblem(message: words, detail: nil)
            }
        }
    }

    /// One change, then the list again. When the server refuses, its own
    /// sentence is shown: it knows which rule said no.
    private func mutate(_ change: () async throws -> Void) async {
        busy = true
        defer { busy = false }
        do {
            try await change()
            problem = nil
            await reload()
        } catch {
            if let words = model.words(for: error, fallback: "That change did not save.") {
                problem = LoadProblem(message: words, detail: nil)
            }
        }
    }
}

// MARK: - TaskRow (jm/TaskRow)

struct TaskRow: View {
    var task: TaskItem
    var canStatus: Bool
    var canManage: Bool
    var people: [SelectOption]
    var busy: Bool
    var onStatus: (String) -> Void
    var onAssign: (String?) -> Void
    var onArchive: () -> Void
    var calendarEnabled: Bool = false
    var onPriority: (String) -> Void = { _ in }
    var onCalendar: (Bool) -> Void = { _ in }
    /// Owner, admin, or the person who added it. Asks before it calls onDelete.
    var canDelete: Bool = false
    var onDelete: () -> Void = {}

    @State private var confirmingDelete = false

    private static let priorities = [
        SelectOption(value: "high", label: "High"),
        SelectOption(value: "medium", label: "Medium"),
        SelectOption(value: "low", label: "Low"),
    ]

    private var status: String { task.status ?? "open" }
    private var onCalendarNow: Bool { (task.calendarOn ?? 0) == 1 }
    private var showCalendar: Bool { calendarEnabled && canStatus && !settled }
    private var settled: Bool { status == "done" || status == "archived" }

    private var dueColor: Color {
        if task.isOverdue == true { return .cfDg }
        if (task.dueLabel ?? "").localizedCaseInsensitiveContains("today") { return .cfWn }
        return .cfF2
    }

    private var priorityColor: Color {
        switch task.priority {
        case "high": return .cfDg
        case "medium": return .jmAccent
        default: return .cfF3
        }
    }

    private var who: String {
        let name = task.assigneeName ?? ""
        if name.isEmpty { return "Unassigned" }
        return Wording.firstName(name)
    }

    var body: some View {
        HStack(alignment: .top, spacing: 2) {
            checkbox
            VStack(alignment: .leading, spacing: 6) {
                Text(task.title)
                    .font(CFType.font(16, .medium))
                    .strikethrough(settled)
                    .foregroundStyle(settled ? Color.cfF2 : Color.cfFg)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 8) {
                    Text(TaskWording.priorityLabel(task.priority))
                        .font(WarmEditorial.sans(11, weight: .semibold))
                        .foregroundStyle(priorityColor)
                    Text("·")
                        .font(WarmEditorial.sans(11))
                        .foregroundStyle(WarmEditorial.taupeLight)
                    Text(Wording.initials(task.assigneeName))
                        .font(CFType.font(10, .semibold))
                        .foregroundStyle(Color.cfFg)
                        .frame(width: 22, height: 22)
                        .background(Color.cfRs, in: Circle())
                        .accessibilityHidden(true)
                    Text(who)
                        .font(CFType.font(13, .regular))
                        .foregroundStyle(Color.cfF2)
                        .lineLimit(1)
                    if let due = task.dueLabel, !due.isEmpty {
                        Text(due)
                            .font(CFType.font(13, .semibold))
                            .foregroundStyle(dueColor)
                            .lineLimit(1)
                    }
                    if task.stale == true {
                        Text("Gone quiet")
                            .font(CFType.font(13, .semibold))
                            .foregroundStyle(Color.cfWn)
                            .lineLimit(1)
                    }
                }
                if let detail = task.detail, !detail.isEmpty, detail.localizedCaseInsensitiveContains("approval") {
                    HStack(spacing: 6) {
                        CFIcon(name: .sparkle, size: 15)
                        Text(detail)
                            .font(CFType.font(14, .medium))
                            .lineLimit(1)
                    }
                    .foregroundStyle(Color.cfFg)
                    .frame(minHeight: 32, alignment: .leading)
                } else if let detail = task.detail, !detail.isEmpty {
                    Text(detail)
                        .font(CFType.font(13, .regular))
                        .foregroundStyle(Color.cfF2)
                        .lineLimit(2)
                }
                if (canStatus && status != "archived") || canManage || canDelete {
                    FlowLayout(spacing: JM.Space.s1, lineSpacing: JM.Space.s1) {
                        if canStatus && status != "archived" {
                            JMButton(status == "done" ? "Reopen" : "Complete", kind: .secondary, size: .sm) {
                                onStatus(status == "done" ? "open" : "done")
                            }
                        }
                        if canManage && status != "archived" {
                            JMSelect(
                                label: "Assign to", value: task.assignee ?? "",
                                options: [SelectOption(value: "", label: "Unassigned")] + people,
                                onChange: { onAssign($0.isEmpty ? nil : $0) })
                            JMButton("Archive", kind: .ghost, size: .sm, action: onArchive)
                        }
                        if canDelete {
                            JMButton("Delete", kind: .ghost, size: .sm) { confirmingDelete = true }
                        }
                    }
                    .disabled(busy)
                    .accessibilityElement(children: .contain)
                    .accessibilityLabel("Task actions")
                }
                if (canManage && status != "archived") || showCalendar {
                    HStack(spacing: JM.Space.s1) {
                        if canManage && status != "archived" {
                            JMSelect(
                                label: "Priority", value: task.priority ?? "medium",
                                options: Self.priorities,
                                onChange: { onPriority($0) })
                        }
                        if showCalendar {
                            JMButton(onCalendarNow ? "On calendar" : "Add to calendar", kind: .ghost, size: .sm) {
                                onCalendar(!onCalendarNow)
                            }
                            .accessibilityValue(onCalendarNow ? "On" : "Off")
                        }
                    }
                    .disabled(busy)
                }
            }
            .padding(.top, 10)
            .padding(.bottom, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .confirmationDialog("Delete this task?", isPresented: $confirmingDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive, action: onDelete)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("It leaves every list and the digest. You can restore it from Recently deleted.")
        }
    }

    @ViewBuilder
    private var checkbox: some View {
        let done = status == "done"
        let next = done ? "open" : "done"
        let mark = ZStack {
            Circle()
                .strokeBorder(done ? Color.cfOk : Color.cfF3, lineWidth: 2)
                .background(Circle().fill(done ? Color.cfOk : Color.clear))
                .frame(width: 24, height: 24)
            if done {
                CFIcon(name: .check, size: 14, weight: 3)
                    .foregroundStyle(Color.cfOn)
            }
        }
        .frame(width: 44, height: 44)
        if canStatus && status != "archived" {
            Button {
                onStatus(next)
            } label: {
                mark
            }
            .buttonStyle(JMPlainStyle())
            .disabled(busy)
            .opacity(busy ? JM.disabledOpacity : 1)
            .accessibilityLabel(done ? "Reopen: \(task.title)" : "Mark done: \(task.title)")
        } else {
            mark.accessibilityLabel(TaskWording.statusLabel(status))
        }
    }
}
