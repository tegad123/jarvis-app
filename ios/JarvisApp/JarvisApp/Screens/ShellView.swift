import SwiftUI
import JarvisKit

/// The signed-in app. Home is Ask Yamin. The bottom pill dock switches
/// Tasks, Leads, Ask, Channels, and Approvals. Channels is for every
/// signed-in person. Approvals stays owner and admin only. The initials
/// button opens the account menu: Members, Inbox, Activity, and Settings.
/// Inbox stays owner and admin only.
enum NavID: String, Equatable {
    case members, feed, approvals, inbox, tasks, leads, settings, channels
}

/// The ungrouped channel list's id in the folded-sections preference.
let ungroupedSectionID = "_channels"

enum Route: Equatable {
    case nav(NavID)
    case thread(String)
}

enum ChannelSheetMode: Equatable {
    case create
    case rename(ThreadItem)
}

enum CategorySheetMode: Equatable {
    case new
    case edit(id: String, name: String)
    case move(threadID: String, threadName: String, current: String)

    var key: String {
        switch self {
        case .new: return "new"
        case .edit(let id, _): return "edit-\(id)"
        case .move(let threadID, _, _): return "move-\(threadID)"
        }
    }
}

struct ShellView: View {
    @EnvironmentObject private var model: AppModel

    @State private var route: Route?
    @State private var menuOpen: Bool
    @State private var homeDraft = ""
    @State private var homePending: [AttachmentItem] = []
    @State private var sendHomeLine = false
    @State private var openTasks = 0
    @State private var leadsDue = 0
    @State private var threads: [ThreadItem]?
    @State private var categories: [CategoryItem] = []
    @State private var jarvisReplies = "mention"
    @State private var callNames = ["yamin", "jarvis", "assistant"]
    @State private var threadsError: String?
    @State private var people: [PersonChoice] = []
    @State private var pending = 0
    @State private var inboxUnread = 0
    @State private var channelSheet: ChannelSheetMode?
    @State private var categorySheet: CategorySheetMode?
    @State private var sheetBusy = false
    @State private var sheetError: String?
    @State private var collapsed: Set<String> = []
    /// The channel just created: it opens on "add people", with Done.
    @State private var justCreated: String?
    /// A preview of a long drawer scrolls the channel list to its last row.
    private let revealListEnd: Bool
    /// Photos from a Share Extension payload, uploaded when the chat opens.
    @State private var shareFiles: [PickedFile] = []
    @State private var shareTaskTitle = ""
    @State private var shareLeadName = ""
    @State private var shareLeadNotes = ""
    @State private var pickingShareChannel = false
    @State private var pendingShareChannel: SharePayload?

    /// Previews open straight onto a screen, or with the menu already open.
    init(route: Route? = nil, menu: Bool = false, revealListEnd: Bool = false) {
        _route = State(initialValue: route)
        _menuOpen = State(initialValue: menu)
        self.revealListEnd = revealListEnd
    }

    private var role: String { model.role }
    private var manager: Bool { model.isManager }
    private var seesInbox: Bool { role == "owner" || role == "admin" }

    private var direct: ThreadItem? { threads?.first { $0.direct } }
    private var channels: [ThreadItem] { (threads ?? []).filter { !$0.direct } }
    private var categoryOptions: [SelectOption] {
        categories.map { SelectOption(value: $0.categoryId, label: $0.name) }
    }

    private var openThread: ThreadItem? {
        guard case .thread(let id) = route else { return nil }
        return threads?.first { $0.threadId == id }
    }

    private func open(_ id: NavID) {
        menuOpen = false
        select(id)
    }

    /// The screen under the dock: Ask when nothing else is open, otherwise
    /// the conversation or the destination the dock or the menu chose.
    @ViewBuilder
    private var shell: some View {
        if let route {
            screen(route)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(WarmEditorial.canvas.ignoresSafeArea())
                .environment(\.jmBack, { self.route = nil })
                .overlay(alignment: .leading) { backSwipe }
        } else {
            ChatHome(
                name: personName,
                approvalCount: manager ? pending : 0,
                unreadCount: inboxUnread,
                followUpCount: leadsDue,
                showInbox: seesInbox,
                showLeads: model.session?.allows("leads") != false,
                draft: $homeDraft,
                pending: $homePending,
                directThreadID: direct?.threadId,
                onMenu: { menuOpen = true },
                onChannels: { open(.channels) },
                onCompose: { homeDraft = ""; homePending = []; sendHomeLine = false },
                onOpen: open,
                onSend: { text in
                    homeDraft = text
                    sendHomeLine = true
                    menuOpen = false
                    if let direct { route = .thread(direct.threadId) }
                }
            )
            .accessibilityHidden(menuOpen)
        }
    }

    /// Owners and admins: Tasks · Leads · Ask · Channels · Approvals.
    /// A member has no Approvals: Tasks · Leads · Ask · Channels.
    /// Channels is on the dock for every signed-in person.
    private var dockTabs: [WarmTab] {
        var left: [WarmTab] = []
        if model.session?.allows("tasks") != false { left.append(.tasks) }
        if model.session?.allows("leads") != false { left.append(.leads) }
        var right: [WarmTab] = [.channels]
        if manager { right.append(.approvals) }
        return left + [.ask] + right
    }

    private var channelUnread: Int {
        channels.filter { $0.unread == true || ($0.mentions ?? 0) > 0 }.count
    }

    private var dockSelection: WarmTab? {
        switch route {
        case nil: return .ask
        case .thread:
            return openThread?.direct == false ? .channels : .ask
        case .nav(.tasks): return .tasks
        case .nav(.leads): return .leads
        case .nav(.channels): return .channels
        case .nav(.approvals): return .approvals
        case .nav: return nil
        }
    }

    private func openDock(_ tab: WarmTab) {
        menuOpen = false
        switch tab {
        case .ask:
            openAsk("")
        case .tasks:
            select(.tasks)
        case .leads:
            select(.leads)
        case .channels:
            select(.channels)
        case .approvals:
            select(.approvals)
        }
    }

    var body: some View {
        ZStack(alignment: .leading) {
            shell
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    WarmDock(
                        tabs: dockTabs, selected: dockSelection, approvalCount: pending,
                        channelCount: channelUnread
                    ) { tab in
                        openDock(tab)
                    }
                }
                .background(WarmEditorial.canvas.ignoresSafeArea())

            if menuOpen {
                Color.cfScrim
                    .ignoresSafeArea()
                    .onTapGesture { menuOpen = false }
                    .accessibilityLabel("Close menu")
                    .accessibilityAddTraits(.isButton)
                    .zIndex(2)
                HomeView(
                nav: menuNav,
                direct: direct,
                sections: sections,
                ungrouped: ungrouped,
                collapsed: collapsed,
                onToggleSection: role == "operator" ? nil : { id in toggleSection(id) },
                loaded: threads != nil,
                error: threadsError,
                manager: manager,
                hasCategories: !categories.isEmpty,
                personName: personName,
                roleLabel: Roles.label(role),
                onSelect: open,
                onOpen: { thread in
                    menuOpen = false
                    homeDraft = ""
                    homePending = []
                    route = .thread(thread.threadId)
                },
                onNewChannel: {
                    sheetError = nil
                    channelSheet = .create
                },
                onNewCategory: {
                    sheetError = nil
                    categorySheet = .new
                },
                onEditCategory: { category in
                    sheetError = nil
                    categorySheet = .edit(id: category.categoryId, name: category.name)
                },
                onRename: { thread in
                    sheetError = nil
                    channelSheet = .rename(thread)
                },
                onMove: { thread in
                    sheetError = nil
                    categorySheet = .move(threadID: thread.threadId, threadName: thread.name, current: thread.categoryId ?? "")
                },
                onArchive: { thread in Task { await archive(thread) } },
                onCompose: { homeDraft = ""; homePending = []; sendHomeLine = false; menuOpen = false; route = nil },
                askSelected: askSelected,
                selectedNav: selectedNav,
                onAsk: { openAsk("") },
                revealListEnd: revealListEnd
                )
                .frame(width: 326)
                .frame(maxHeight: .infinity, alignment: .top)
                .background(Color.cfBg.ignoresSafeArea())
                .overlay(alignment: .trailing) { Rectangle().fill(Color.cfBd).frame(width: 1) }
                .zIndex(3)
            }
        }
        .environment(\.jmMenu, { menuOpen = true })
        .environment(\.jmAsk, openAsk)
        .environment(\.jmOpenNav, open)
        .animation(JM.Motion.easeOut(JM.Motion.sheet), value: route)
        .jmSheet(isPresented: channelSheet != nil, onClose: closeSheets) {
            if let mode = channelSheet {
                NewChannelSheet(
                    mode: mode, categories: categoryOptions, busy: sheetBusy, error: sheetError,
                    onSubmit: { name, category in Task { await submitChannel(mode, name: name, category: category) } },
                    onClose: closeSheets)
            }
        }
        .jmSheet(isPresented: categorySheet != nil, onClose: closeSheets) {
            if let mode = categorySheet {
                CategorySheet(
                    mode: mode, categories: categoryOptions, busy: sheetBusy, error: sheetError,
                    onSave: { value in Task { await submitCategory(mode, value: value, remove: false) } },
                    onDelete: { Task { await submitCategory(mode, value: "", remove: true) } },
                    onClose: closeSheets)
                .id(mode.key)
            }
        }
        .jmSheet(isPresented: pickingShareChannel, onClose: {
            pickingShareChannel = false
            pendingShareChannel = nil
            model.finishShare()
        }) {
            ShareChannelPickSheet(
                channels: channels,
                onPick: { thread in
                    pickingShareChannel = false
                    if let payload = pendingShareChannel {
                        pendingShareChannel = nil
                        openSharedChat(threadID: thread.threadId, payload: payload)
                    }
                },
                onClose: {
                    pickingShareChannel = false
                    pendingShareChannel = nil
                    model.finishShare()
                })
        }
        .task {
            people = (try? await model.client.directory()) ?? []
        }
        .task {
            guard role != "operator" else { return }
            if let prefs = try? await model.client.uiPrefs() { collapsed = Set(prefs.sidebarCollapsed) }
        }
        .task {
            await every(10) { await loadThreads() }
        }
        .task(id: route) {
            await every(20) { await loadPending() }
        }
        .task {
            await every(60) { await loadInboxCount() }
        }
        .task {
            await model.enablePush()
        }
        .onChange(of: model.pushRoute, initial: true) { _, tapped in
            guard let tapped else { return }
            model.pushRoute = nil
            menuOpen = false
            switch tapped {
            case .thread(let id): route = .thread(id)
            case .approvals: select(.approvals)
            case .tasks: select(.tasks)
            }
        }
        .onChange(of: model.pendingShare, initial: true) { _, _ in
            applyPendingShare()
        }
        .onChange(of: threads?.map(\.threadId) ?? []) { _, _ in
            applyPendingShare()
        }
        .onChange(of: route) { _, new in
            if new != .nav(.tasks) { shareTaskTitle = "" }
            if new != .nav(.leads) {
                shareLeadName = ""
                shareLeadNotes = ""
            }
        }
        .task {
            await every(30) { await loadChipCounts() }
        }
    }

    /// A thin strip on the leading edge: drag it right to go back, as the
    /// system's own back swipe does.
    private var backSwipe: some View {
        Color.clear
            .frame(width: 16)
            .frame(maxHeight: .infinity)
            .contentShape(Rectangle())
            .gesture(
                DragGesture(minimumDistance: 24).onEnded { value in
                    if value.translation.width > 60, abs(value.translation.height) < 80 { route = nil }
                }
            )
            .accessibilityHidden(true)
    }

    // MARK: What the home list shows

    private var personName: String {
        let name = model.session?.displayName ?? ""
        return name.isEmpty ? "Signed in" : name
    }

    private var askSelected: Bool {
        if route == nil { return true }
        if case .thread(let id) = route, id == direct?.threadId { return true }
        return false
    }

    private var selectedNav: NavID? {
        if case .nav(let id) = route { return id }
        return nil
    }

    /// An empty line returns to the new chat. A line opens the private thread
    /// with that text in the composer, and does not send it.
    private func openAsk(_ line: String) {
        menuOpen = false
        sendHomeLine = false
        if line.isEmpty {
            route = nil
            return
        }
        homeDraft = line
        if let direct {
            route = .thread(direct.threadId)
        } else {
            route = nil
        }
    }

    /// The initials menu. Tasks, Leads, Ask, Channels, and Approvals live on
    /// the dock. Members and Inbox stay owner and admin only; a member never
    /// sees them.
    private var menuNav: [NavItem] {
        var items: [NavItem] = []
        if manager {
            items.append(NavItem(id: .members, label: "Members", icon: .members))
        }
        if seesInbox {
            items.append(NavItem(id: .inbox, label: "Inbox", icon: .inbox, count: inboxUnread, attention: inboxUnread > 0))
        }
        items.append(NavItem(id: .feed, label: "Activity", icon: .activity))
        if Roles.canSeeSettings(role) {
            items.append(NavItem(id: .settings, label: "Settings", icon: .settings))
        }
        return items
    }

    /// One section per category. A member only sees the ones with channels.
    private var sections: [HomeSection] {
        categories
            .map { category in
                HomeSection(category: category, channels: channels.filter { $0.categoryId == category.categoryId })
            }
            .filter { manager || !$0.channels.isEmpty }
    }

    private var ungrouped: [ThreadItem] {
        let known = Set(categories.map(\.categoryId))
        return channels.filter { thread in
            guard let id = thread.categoryId, !id.isEmpty else { return true }
            return !known.contains(id)
        }
    }

    private func select(_ id: NavID) {
        if id == .settings && !Roles.canSeeSettings(role) { return }
        if id == .inbox && !seesInbox { return }
        if (id == .members || id == .approvals) && !manager { return }
        route = .nav(id)
    }

    /// Puts a Share Extension payload on the matching screen. Waits for the
    /// channel list when the destination is a conversation. Clears the App
    /// Group item once the screen has it, so a later launch does not repeat.
    private func applyPendingShare() {
        guard let payload = model.pendingShare else { return }
        if pickingShareChannel { return }
        menuOpen = false
        switch payload.destination {
        case .ask:
            if threads == nil && threadsError == nil { return }
            shareFiles = model.shareFiles(for: payload)
            homePending = []
            let line = payload.composerText
            if line.isEmpty && shareFiles.isEmpty {
                model.finishShare()
                return
            }
            homeDraft = line
            sendHomeLine = false
            if let direct {
                route = .thread(direct.threadId)
            } else {
                route = nil
            }
            model.finishShare()
        case .channel:
            if threads == nil && threadsError == nil { return }
            if let id = payload.channelId, threads?.contains(where: { $0.threadId == id }) == true {
                openSharedChat(threadID: id, payload: payload)
            } else {
                pendingShareChannel = payload
                pickingShareChannel = true
            }
        case .task:
            // POST /api/tasks takes a title, not files. Keep a mention so the
            // photos are not dropped without a word.
            shareTaskTitle = ShareWording.textKeepingPhotoMention(
                payload.composerText, imageCount: payload.imagePaths.count)
            shareFiles = []
            select(.tasks)
            model.finishShare()
        case .lead:
            let prefill = ShareWording.leadPrefill(payload.composerText)
            shareLeadName = prefill.name
            let notes = prefill.notes.isEmpty && prefill.name.isEmpty ? payload.composerText : prefill.notes
            shareLeadNotes = ShareWording.textKeepingPhotoMention(
                notes, imageCount: payload.imagePaths.count)
            shareFiles = []
            select(.leads)
            model.finishShare()
        }
    }

    private func openSharedChat(threadID: String, payload: SharePayload) {
        shareFiles = model.shareFiles(for: payload)
        homePending = []
        homeDraft = payload.composerText
        sendHomeLine = false
        route = .thread(threadID)
        model.finishShare()
    }

    // MARK: Screens

    @ViewBuilder
    private func screen(_ route: Route) -> some View {
        switch route {
        case .thread(let id):
            if let thread = openThread {
                ChatScreen(
                    thread: thread, people: people, jarvisReplies: jarvisReplies, callNames: callNames,
                    openingLine: homeDraft,
                    sendOpening: sendHomeLine,
                    openingFiles: shareFiles,
                    openingAttachments: homePending,
                    pendingApprovals: manager ? pending : 0,
                    onRead: { markRead(id) },
                    onThreadsChanged: { Task { await loadThreads() } },
                    onConsumeOpening: { homeDraft = ""; homePending = []; sendHomeLine = false; shareFiles = [] },
                    onApprovals: { open(.approvals) },
                    onNewChat: { homeDraft = ""; homePending = []; sendHomeLine = false; shareFiles = []; self.route = nil },
                    startAdding: manager && justCreated == thread.threadId,
                    onAddingDone: { justCreated = nil })
                .id(thread.threadId)
            } else if threads == nil && threadsError == nil {
                Color.jmBg
            } else {
                Page(title: "Yamin") {
                    EmptyState(icon: .chat, text: threadsError ?? "Pick a conversation.")
                }
            }
        case .nav(let id):
            switch id {
            case .members:
                if manager { MembersScreen() }
            case .feed:
                ActivityScreen()
            case .approvals:
                if !manager && role != "operator" {
                    EmptyView()
                } else if role == "operator" {
                    Page(title: "Approvals") {
                        EmptyState(icon: .approvals, text: "Approvals are the account’s people to make.")
                    }
                } else {
                    ApprovalsScreen(onDecided: { Task { await loadPending() } })
                }
            case .inbox:
                if seesInbox { InboxScreen() }
            case .channels:
                ChannelsScreen(
                    sections: sections,
                    ungrouped: ungrouped,
                    loaded: threads != nil,
                    error: threadsError,
                    manager: manager,
                    hasCategories: !categories.isEmpty,
                    collapsed: collapsed,
                    onToggleSection: role == "operator" ? nil : { id in toggleSection(id) },
                    onOpen: { thread in
                        homeDraft = ""
                        homePending = []
                        sendHomeLine = false
                        self.route = .thread(thread.threadId)
                    },
                    onNewChannel: {
                        sheetError = nil
                        channelSheet = .create
                    },
                    onNewCategory: {
                        sheetError = nil
                        categorySheet = .new
                    },
                    onEditCategory: { category in
                        sheetError = nil
                        categorySheet = .edit(id: category.categoryId, name: category.name)
                    },
                    onRename: { thread in
                        sheetError = nil
                        channelSheet = .rename(thread)
                    },
                    onMove: { thread in
                        sheetError = nil
                        categorySheet = .move(threadID: thread.threadId, threadName: thread.name, current: thread.categoryId ?? "")
                    },
                    onArchive: { thread in Task { await archive(thread) } })
            case .tasks:
                TasksScreen(people: people, composing: !shareTaskTitle.isEmpty, openingTitle: shareTaskTitle)
            case .leads:
                LeadsScreen(
                    people: people, composing: !shareLeadName.isEmpty || !shareLeadNotes.isEmpty,
                    openingName: shareLeadName, openingNotes: shareLeadNotes)
            case .settings:
                SettingsScreen()
            }
        }
    }

    // MARK: Loading

    private func every(_ seconds: Double, _ work: () async -> Void) async {
        while !Task.isCancelled {
            await work()
            try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        }
    }

    @discardableResult
    private func loadThreads() async -> Bool {
        do {
            let response = try await model.client.threads()
            threads = response.threads
            categories = response.categories ?? []
            if let replies = response.jarvisReplies { jarvisReplies = replies }
            if let names = response.callNames, !names.isEmpty { callNames = names }
            threadsError = nil
            model.cacheShareChannels(response.threads)
            applyPendingShare()
            return true
        } catch {
            if model.words(for: error, fallback: "") != nil {
                threadsError = "Could not load your conversations."
            }
            return false
        }
    }

    private func loadPending() async {
        if role == "operator" || !manager { return }
        do {
            let waiting = try await model.client.approvals().filter(\.isPending).count
            let toReview = (try? await model.client.tasksToReview().count) ?? 0
            pending = waiting + toReview
        } catch {
            _ = model.words(for: error, fallback: "")
        }
    }

    private func loadInboxCount() async {
        guard seesInbox else { return }
        do {
            inboxUnread = try await model.client.inbox().waiting
        } catch {
            _ = model.words(for: error, fallback: "")
        }
    }

    /// Chip numbers from the same pages the screens use, one row each.
    private func loadChipCounts() async {
        if model.session?.allows("tasks") != false {
            if let page = try? await model.client.tasksResponse(limit: 1), !Task.isCancelled {
                openTasks = (page.counts?.open ?? 0) + (page.counts?.inProgress ?? 0)
            }
        }
        if model.session?.allows("leads") != false {
            if let page = try? await model.client.leadsResponse(limit: 1), !Task.isCancelled {
                leadsDue = page.counts?.due ?? 0
            }
        }
    }

    private func toggleSection(_ id: String) {
        if collapsed.contains(id) { collapsed.remove(id) } else { collapsed.insert(id) }
        let next = Array(collapsed).sorted()
        Task {
            do {
                _ = try await model.client.setSidebarCollapsed(next)
            } catch {
                _ = model.words(for: error, fallback: "")
            }
        }
    }

    private func markRead(_ id: String) {
        guard let index = threads?.firstIndex(where: { $0.threadId == id }) else { return }
        threads?[index].unread = false
        threads?[index].unreadCount = 0
        threads?[index].mentions = 0
    }

    // MARK: Channel and category changes

    private func closeSheets() {
        channelSheet = nil
        categorySheet = nil
        sheetError = nil
    }

    private func archive(_ thread: ThreadItem) async {
        do {
            try await model.client.archiveThread(id: thread.threadId)
            if route == .thread(thread.threadId) { route = nil }
            await loadThreads()
        } catch {
            if let words = model.words(for: error, fallback: "Could not archive that channel.") {
                threadsError = words
            }
        }
    }

    private func submitChannel(_ mode: ChannelSheetMode, name: String, category: String) async {
        sheetBusy = true
        sheetError = nil
        defer { sheetBusy = false }
        do {
            switch mode {
            case .create:
                let created = try await model.client.createThread(name: name, categoryID: category.isEmpty ? nil : category)
                channelSheet = nil
                await loadThreads()
                justCreated = created.threadId
                route = .thread(created.threadId)
            case .rename(let thread):
                try await model.client.renameThread(id: thread.threadId, name: name)
                channelSheet = nil
                await loadThreads()
            }
        } catch {
            sheetError = model.words(for: error, fallback: "That did not work.")
        }
    }

    private func submitCategory(_ mode: CategorySheetMode, value: String, remove: Bool) async {
        sheetBusy = true
        sheetError = nil
        defer { sheetBusy = false }
        do {
            switch mode {
            case .new:
                try await model.client.createCategory(name: value)
            case .edit(let id, _):
                if remove {
                    try await model.client.deleteCategory(id: id)
                } else {
                    try await model.client.renameCategory(id: id, name: value)
                }
            case .move(let threadID, _, _):
                try await model.client.setThreadCategory(id: threadID, categoryID: value.isEmpty ? nil : value)
            }
            categorySheet = nil
            await loadThreads()
        } catch {
            sheetError = model.words(for: error, fallback: "That did not work.")
        }
    }
}

// MARK: - Home (jm/Sidebar/Sidebar.tsx, full width on a phone)

struct NavItem: Identifiable {
    var id: NavID
    var label: String
    var icon: JarvisIcon
    var count = 0
    var attention = false
}

enum HomeLine: Identifiable {
    case direct(ThreadItem)
    case heading(String, String, CategoryItem?)
    case channel(ThreadItem)
    case note(String, String)

    var id: String {
        switch self {
        case .direct(let thread): return "direct-\(thread.threadId)"
        case .heading(_, let key, _): return "heading-\(key)"
        case .channel(let thread): return "channel-\(thread.threadId)"
        case .note(let key, _): return "note-\(key)"
        }
    }
}

struct HomeSection: Identifiable {
    var category: CategoryItem
    var channels: [ThreadItem]
    var id: String { category.categoryId }
}

struct HomeView: View {
    @EnvironmentObject private var model: AppModel

    var nav: [NavItem]
    var direct: ThreadItem?
    var sections: [HomeSection]
    var ungrouped: [ThreadItem]
    /// Section ids folded shut; `ungroupedSectionID` is the loose channels.
    var collapsed: Set<String> = []
    /// Fold or open a section; nil where sections cannot fold.
    var onToggleSection: ((String) -> Void)?
    var loaded: Bool
    var error: String?
    var manager: Bool
    var hasCategories: Bool
    var personName: String
    var roleLabel: String
    var onSelect: (NavID) -> Void
    var onOpen: (ThreadItem) -> Void
    var onNewChannel: () -> Void
    var onNewCategory: () -> Void
    var onEditCategory: (CategoryItem) -> Void
    var onRename: (ThreadItem) -> Void
    var onMove: (ThreadItem) -> Void
    var onArchive: (ThreadItem) -> Void
    var onCompose: () -> Void = {}
    /// Ask Yamin is the selected row on a new chat and on the private thread.
    var askSelected = false
    var selectedNav: NavID?
    var onAsk: () -> Void = {}
    /// Scroll the channel list to its last row once the channels have loaded.
    var revealListEnd = false

    @State private var search = ""

    private var query: String {
        search.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var visibleNav: [NavItem] {
        guard !query.isEmpty else { return nav }
        return nav.filter { $0.label.localizedCaseInsensitiveContains(query) }
    }

    private var anyChannel: Bool {
        !ungrouped.isEmpty || sections.contains { !$0.channels.isEmpty }
    }

    private func matches(_ text: String) -> Bool {
        query.isEmpty || text.localizedCaseInsensitiveContains(query)
    }

    /// One row per channel, so the home list builds the rows on screen.
    private var homeLines: [HomeLine] {
        var lines: [HomeLine] = []
        if let direct, matches(direct.name) || matches("Ask Yamin") || query.isEmpty {
            lines.append(.direct(direct))
        }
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

    /// Folded only: how many channels inside have something new.
    private func newInside(_ id: String) -> Int {
        let rows = id == ungroupedSectionID ? ungrouped : (sections.first { $0.id == id }?.channels ?? [])
        return rows.filter { $0.unread == true || ($0.mentions ?? 0) > 0 }.count
    }

    /// The last row's id, so a preview can scroll there after the list loads.
    private var listEndToken: String { homeLines.last?.id ?? "" }

    var body: some View {
        GeometryReader { proxy in
            content(HomeLayout(
                height: proxy.size.height,
                safeTop: proxy.safeAreaInsets.top, safeBottom: proxy.safeAreaInsets.bottom))
        }
        // A sheet's keyboard must not re-space the list behind it.
        .ignoresSafeArea(.keyboard)
        .background(Color.cfBg.ignoresSafeArea())
    }

    private func content(_ layout: HomeLayout) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            chrome(layout)
            channelList(layout)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            footerBar(layout)
        }
    }

    /// Title, search, and the fixed nav. Opaque, with a hairline under
    /// Settings, so a channel row cannot show through the boundary.
    private func chrome(_ layout: HomeLayout) -> some View {
        VStack(alignment: .leading, spacing: layout.gap) {
            HStack {
                Text("Yamin")
                    .jmText(.heading)
                    .foregroundStyle(Color.jmFg)
                    .lineLimit(1)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 0)
                if manager {
                    JMButton(icon: .compose, kind: .ghost, label: "New channel", action: onNewChannel)
                }
            }
            .frame(minHeight: JM.Size.control)
            .padding(.leading, JM.Space.s3)

            HStack(spacing: 8) {
                HStack(spacing: 8) {
                    CFIcon(name: .search, size: 18)
                        .foregroundStyle(Color.cfF3)
                    TextField("Search", text: $search, prompt: Text("Search").foregroundColor(Color.cfF3))
                        .font(CFType.font(16, .regular))
                        .foregroundStyle(Color.cfFg)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                }
                .padding(.horizontal, 14)
                .frame(height: 44)
                .frame(maxWidth: .infinity)
                .background(Color.cfSf, in: Capsule())
                CFIconButton(name: .compose, label: "New chat", action: onCompose)
            }

            VStack(spacing: 0) {
                if query.isEmpty || "Ask Yamin".localizedCaseInsensitiveContains(query) {
                    navButton(
                        title: "Ask Yamin", icon: .sparkle, filled: true, selected: askSelected,
                        badge: nil, action: onAsk)
                }
                ForEach(visibleNav) { item in
                    navRow(item)
                }
            }
            .padding(.top, 12)
        }
        .padding(.horizontal, JM.Space.s3)
        .padding(.top, layout.top)
        .padding(.bottom, layout.gap)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.cfBg)
        .overlay(alignment: .bottom) {
            Rectangle().fill(Color.cfBd).frame(height: 1)
        }
        .zIndex(1)
    }

    /// The channel list ends where the nav ends and where the footer begins.
    private func channelList(_ layout: HomeLayout) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                rows(layout, lazy: !revealListEnd)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.bottom, JM.Space.s2)
            }
            .scrollBounceBehavior(.basedOnSize)
            .defaultScrollAnchor(revealListEnd ? .bottom : .top)
            .onChange(of: listEndToken, initial: true) { _, token in
                guard revealListEnd, !token.isEmpty else { return }
                proxy.scrollTo(token, anchor: .bottom)
            }
        }
        .padding(.horizontal, JM.Space.s3)
        .background(Color.cfBg)
        .clipped()
    }

    @ViewBuilder
    private func rows(_ layout: HomeLayout, lazy: Bool) -> some View {
        if lazy {
            LazyVStack(alignment: .leading, spacing: layout.gap) {
                ForEach(homeLines) { line in
                    lineView(line, layout: layout)
                }
            }
        } else {
            VStack(alignment: .leading, spacing: layout.gap) {
                ForEach(homeLines) { line in
                    lineView(line, layout: layout)
                }
            }
        }
    }

    @ViewBuilder
    private func lineView(_ line: HomeLine, layout: HomeLayout) -> some View {
        switch line {
        case .direct(let thread):
            ConversationRow(thread: thread, onTap: { onOpen(thread) })
        case .heading(let label, _, let category):
            if let category {
                sectionHeading(label, id: category.categoryId, below: layout.headingGap) {
                    if manager {
                        JMButton(icon: .more, kind: .ghost, label: "Edit \(category.name)") {
                            onEditCategory(category)
                        }
                    }
                }
            } else {
                sectionHeading(label, id: ungroupedSectionID, below: layout.headingGap) {
                    if manager {
                        JMButton(icon: .plus, kind: .ghost, label: "New category", action: onNewCategory)
                    }
                }
            }
        case .channel(let thread):
            channelRow(thread)
        case .note(_, let text):
            note(text)
        }
    }

    private func navIcon(_ id: NavID) -> CFIcon.Name {
        switch id {
        case .members: return .members
        case .approvals: return .checkCircle
        case .inbox: return .inbox
        case .channels: return .folder
        case .tasks: return .tasks
        case .leads: return .person
        case .feed: return .clock
        case .settings: return .more
        }
    }

    private func navRow(_ item: NavItem) -> some View {
        navButton(
            title: item.label, icon: navIcon(item.id), filled: false,
            selected: selectedNav == item.id,
            badge: item.count > 0 ? item.count : nil,
            action: { onSelect(item.id) })
    }

    /// 44pt, radius 12. The selected row is 16/500 on the surface fill;
    /// the others are 16/400 with no fill.
    private func navButton(
        title: String, icon: CFIcon.Name, filled: Bool, selected: Bool, badge: Int?,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            HStack(spacing: 12) {
                CFIcon(name: icon, size: 20, filled: filled)
                Text(title)
                    .font(CFType.font(16, selected ? .medium : .regular))
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(maxWidth: .infinity, alignment: .leading)
                if let badge {
                    CFCount(text: "\(badge)")
                        .accessibilityLabel("\(badge) waiting on you")
                }
            }
            .foregroundStyle(Color.cfFg)
            .padding(.horizontal, 12)
            .frame(height: 44)
            .background(
                selected ? Color.cfSf : Color.clear,
                in: RoundedRectangle(cornerRadius: 12, style: .continuous))
        }
        .buttonStyle(JMPlainStyle())
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    /// Tapping the heading folds the section (the web's chevron button).
    private func sectionHeading<Trailing: View>(
        _ label: String, id: String, below: CGFloat, @ViewBuilder trailing: () -> Trailing
    ) -> some View {
        let shut = isShut(id)
        let fresh = shut ? newInside(id) : 0
        return HStack(spacing: JM.Space.s1) {
            Button {
                onToggleSection?(id)
            } label: {
                HStack(spacing: JM.Space.s2) {
                    if onToggleSection != nil {
                        Icon(.chevron, size: 14)
                            .foregroundStyle(Color.jmFgSecondary)
                            .rotationEffect(.degrees(shut ? 0 : 90))
                    }
                    Text(label)
                        .font(CFType.font(16, .semibold))
                        .foregroundStyle(Color.jmFg)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if fresh > 0 {
                        Text("\(fresh)").jmText(.caption).foregroundStyle(Color.jmFgSecondary)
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
        .frame(minHeight: JM.Size.control)
        .padding(.leading, JM.Space.s3)
        .padding(.bottom, below)
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .jmText(.bodySm)
            .foregroundStyle(Color.jmFgSecondary)
            .padding(.horizontal, JM.Space.s3)
            .fixedSize(horizontal: false, vertical: true)
    }

    /// A channel row. The web's row menu (right-click, or the hover button)
    /// is the long-press menu here.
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

    /// Profile row. Opaque drawer surface, so a channel cannot draw through
    /// the name, and the list ends above it via safeAreaInset.
    private func footerBar(_ layout: HomeLayout) -> some View {
        HStack(spacing: JM.Space.s2) {
            Avatar(name: personName)
            VStack(alignment: .leading, spacing: 0) {
                Text(personName)
                    .jmText(.label)
                    .foregroundStyle(Color.jmFg)
                    .lineLimit(1)
                    .truncationMode(.tail)
                if !roleLabel.isEmpty {
                    Text(roleLabel)
                        .jmText(.caption)
                        .foregroundStyle(Color.jmFgSecondary)
                        .lineLimit(1)
                        .truncationMode(.tail)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            JMButton(
                icon: model.light ? .moon : .sun, kind: .ghost,
                label: model.light ? "Switch to dark" : "Switch to light"
            ) {
                model.light.toggle()
            }
            .layoutPriority(1)
            JMButton(icon: .signout, kind: .ghost, label: "Sign out") {
                Task { await model.signOut() }
            }
            .layoutPriority(1)
        }
        .padding(.leading, JM.Space.s1)
        .padding(.horizontal, JM.Space.s3)
        .padding(.top, JM.Space.s3)
        .padding(.bottom, layout.bottom > 0 ? layout.bottom : JM.Space.s2)
        .frame(maxWidth: .infinity)
        .background(Color.cfBg)
        .overlay(alignment: .top) {
            Rectangle().fill(Color.cfBd).frame(height: 1)
        }
    }
}

/// The home screen's vertical spacing.
///
/// The web's sidebar is spaced for the 852pt-tall viewport its reference
/// screenshots are taken at, where the whole list down to the last channel
/// is on screen with no scrolling. A phone gives the app less than that: an
/// iPhone 17 keeps 62pt for the Dynamic Island and 34pt for the home
/// indicator, which leaves 778pt, and at that height the web's own spacing
/// pushes the last row ("Team" in the reference) below the fold. So below
/// the reference height the gaps close up, and nothing else changes: every
/// row, icon and type size is the web's.
struct HomeLayout: Equatable {
    /// Above the "Jarvis" heading and below the footer.
    var top: CGFloat
    var bottom: CGFloat
    /// Between the heading, the tabs, the list and the footer, and between
    /// the sections of the list (the web's gap-jm-4).
    var gap: CGFloat
    /// Under a section's heading (the web's mb-jm-1).
    var headingGap: CGFloat

    /// The web's spacing, unchanged.
    static let web = HomeLayout(top: JM.Space.s3, bottom: JM.Space.s3, gap: JM.Space.s4, headingGap: JM.Space.s1)

    /// The viewport height of the web reference screenshots.
    static let referenceHeight: CGFloat = 852

    init(top: CGFloat, bottom: CGFloat, gap: CGFloat, headingGap: CGFloat) {
        self.top = top
        self.bottom = bottom
        self.gap = gap
        self.headingGap = headingGap
    }

    /// `height` is what the screen leaves the app between its safe areas.
    init(height: CGFloat, safeTop: CGFloat, safeBottom: CGFloat) {
        guard height < Self.referenceHeight else {
            self = .web
            return
        }
        // The status bar and the home indicator already stand in for the
        // web's 12pt of padding at those two edges.
        self.init(
            top: safeTop > 0 ? 0 : JM.Space.s3,
            bottom: safeBottom > 0 ? 0 : JM.Space.s3,
            gap: JM.Space.s2,
            headingGap: 0)
    }

    /// How tall the home screen is with nothing scrolled: `tabs` rows in the
    /// tab list, the Ask Jarvis row, and one entry per section with its
    /// number of channel rows. The row heights are the web's.
    func height(tabs: Int, direct: Bool, sections: [Int]) -> CGFloat {
        let control = JM.Size.control
        let row: CGFloat = 58
        let nav = CGFloat(tabs) * control + CGFloat(max(tabs - 1, 0)) * 2
        var blocks: [CGFloat] = direct ? [row] : []
        for channels in sections {
            blocks.append(control + headingGap + CGFloat(channels) * (2 + row))
        }
        let list = blocks.reduce(0, +) + CGFloat(max(blocks.count - 1, 0)) * gap
        let footer = JM.Space.s3 + control
        return top + control + gap + nav + gap + list + gap + footer + bottom
    }
}

/// A full-width row that tints while pressed, as the web's rows do on hover.
struct JMRowStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .background(
                configuration.isPressed ? Color.jmPanel : Color.clear,
                in: RoundedRectangle(cornerRadius: JM.Radius.md, style: .continuous))
            .contentShape(RoundedRectangle(cornerRadius: JM.Radius.md, style: .continuous))
    }
}

/// The accent pill with a number: approvals waiting, mentions of you.
struct CountBadge: View {
    var count: Int
    /// Mentions draw "@1"; a plain count leaves this empty.
    var prefix = ""

    var body: some View {
        CFCount(text: "\(prefix)\(count)")
    }
}

// MARK: - ConversationRow (jm/ConversationRow)

struct ConversationRow: View {
    var thread: ThreadItem
    var onTap: () -> Void

    private var preview: String {
        guard let text = thread.preview, !text.isEmpty else {
            return thread.direct ? "Your direct line. Always here." : "No messages yet"
        }
        let who: String
        if thread.previewRole == "assistant" {
            who = "Yamin: "
        } else if thread.previewRole == "user", thread.previewMine == true || thread.direct {
            who = "You: "
        } else if thread.previewRole == "user", let author = thread.previewAuthorName, !author.isEmpty {
            who = "\(author): "
        } else {
            who = ""
        }
        return who + text
    }

    private var time: String? {
        let quiet = !thread.direct && JarvisTime.isQuiet(thread.lastMessageAt)
        let stamp = JarvisTime.relative(thread.lastMessageAt)
        if stamp.isEmpty { return quiet ? "Quiet" : nil }
        return quiet ? "Quiet · \(stamp)" : stamp
    }

    private var unread: Bool { thread.unread == true }
    private var mentions: Int { thread.mentions ?? 0 }

    var body: some View {
        Button(action: onTap) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: JM.Space.s2) {
                    if thread.direct {
                        Icon(.chat, size: 16).foregroundStyle(Color.jmFgSecondary)
                    } else if thread.createdBy == "jarvis" {
                        Icon(.spark, size: 14)
                            .foregroundStyle(Color.jmFgSecondary)
                            .accessibilityHidden(false)
                            .accessibilityLabel("Opened by Yamin")
                    }
                    Text(ProductName.conversationTitle(thread.name, direct: thread.direct))
                        .jmText(.label, weight: unread ? .semibold : nil)
                        .foregroundStyle(Color.jmFg)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let time {
                        Text(time)
                            .jmText(.caption)
                            .foregroundStyle(Color.jmFgSecondary)
                            .fixedSize()
                    }
                    if mentions > 0 {
                        CountBadge(count: mentions, prefix: "@")
                            .accessibilityLabel("\(mentions) \(mentions == 1 ? "mention" : "mentions") of you")
                    } else if unread {
                        Circle()
                            .fill(Color.cfAc)
                            .frame(width: 8, height: 8)
                            .padding(.trailing, 7)
                            .accessibilityLabel("Unread")
                    }
                }
                Text(preview)
                    .jmText(.bodySm)
                    .foregroundStyle(Color.jmFgSecondary)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, JM.Space.s3)
            .padding(.vertical, JM.Space.s2)
        }
        .buttonStyle(JMRowStyle())
    }
}

// MARK: - NewChannelSheet (jm/NewChannelSheet)

struct NewChannelSheet: View {
    var mode: ChannelSheetMode
    var categories: [SelectOption]
    var busy: Bool
    var error: String?
    var onSubmit: (String, String) -> Void
    var onClose: () -> Void

    @State private var name: String
    @State private var category = ""

    init(
        mode: ChannelSheetMode, categories: [SelectOption], busy: Bool, error: String?,
        onSubmit: @escaping (String, String) -> Void, onClose: @escaping () -> Void
    ) {
        self.mode = mode
        self.categories = categories
        self.busy = busy
        self.error = error
        self.onSubmit = onSubmit
        self.onClose = onClose
        if case .rename(let thread) = mode {
            _name = State(initialValue: thread.name)
        } else {
            _name = State(initialValue: "")
        }
    }

    private var renaming: Bool { mode != .create }
    private var trimmed: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        JMSheet(title: renaming ? "Rename channel" : "New channel", onClose: onClose) {
            VStack(alignment: .leading, spacing: JM.Space.s3) {
                JMField("e.g. 128 Alder Ave", text: $name, large: true, onSubmit: submit)
                    .disabled(busy)
                    .accessibilityLabel("Channel name")
                    .onChange(of: name) { _, typed in
                        if typed.count > 120 { name = String(typed.prefix(120)) }
                    }
                if !renaming && !categories.isEmpty {
                    HStack(spacing: JM.Space.s3) {
                        Text("Category").jmText(.bodySm).foregroundStyle(Color.jmFgSecondary)
                        Spacer(minLength: 0)
                        JMSelect(
                            label: "Category", value: category,
                            options: [SelectOption(value: "", label: "No category")] + categories,
                            onChange: { category = $0 })
                        .disabled(busy)
                    }
                }
                JMButton(busy ? "Working…" : (renaming ? "Save" : "Create"), kind: .primary, wide: true, tall: true, action: submit)
                    .disabled(busy || trimmed.isEmpty)
                if let error, !error.isEmpty {
                    ErrorLine(error)
                }
            }
        }
    }

    private func submit() {
        if !trimmed.isEmpty && !busy { onSubmit(trimmed, category) }
    }
}

// MARK: - CategorySheet (components/CategorySheet.tsx)

struct CategorySheet: View {
    var mode: CategorySheetMode
    var categories: [SelectOption]
    var busy: Bool
    var error: String?
    var onSave: (String) -> Void
    var onDelete: () -> Void
    var onClose: () -> Void

    @State private var value: String
    @State private var confirm = false

    init(
        mode: CategorySheetMode, categories: [SelectOption], busy: Bool, error: String?,
        onSave: @escaping (String) -> Void, onDelete: @escaping () -> Void, onClose: @escaping () -> Void
    ) {
        self.mode = mode
        self.categories = categories
        self.busy = busy
        self.error = error
        self.onSave = onSave
        self.onDelete = onDelete
        self.onClose = onClose
        switch mode {
        case .new: _value = State(initialValue: "")
        case .edit(_, let name): _value = State(initialValue: name)
        case .move(_, _, let current): _value = State(initialValue: current)
        }
    }

    private var moving: Bool {
        if case .move = mode { return true }
        return false
    }

    private var editing: Bool {
        if case .edit = mode { return true }
        return false
    }

    private var title: String {
        switch mode {
        case .new: return "New category"
        case .edit: return "Edit category"
        case .move(_, let threadName, _): return "Move \(threadName)"
        }
    }

    private var submitLabel: String {
        if busy { return "Working…" }
        switch mode {
        case .new: return "Add"
        case .edit: return "Save"
        case .move: return "Move"
        }
    }

    private var trimmed: String { value.trimmingCharacters(in: .whitespacesAndNewlines) }

    var body: some View {
        JMSheet(
            title: title,
            subtitle: moving ? "Who can see the channel doesn’t change." : nil,
            onClose: onClose
        ) {
            VStack(alignment: .leading, spacing: JM.Space.s3) {
                if moving {
                    HStack(spacing: JM.Space.s3) {
                        Text("Category").jmText(.bodySm).foregroundStyle(Color.jmFgSecondary)
                        Spacer(minLength: 0)
                        JMSelect(
                            label: "Category", value: value,
                            options: [SelectOption(value: "", label: "No category")] + categories,
                            onChange: { value = $0 })
                        .disabled(busy)
                    }
                } else {
                    JMField("e.g. Listings", text: $value, large: true, onSubmit: submit)
                        .disabled(busy)
                        .accessibilityLabel("Category name")
                        .onChange(of: value) { _, typed in
                            if typed.count > 60 { value = String(typed.prefix(60)) }
                        }
                }
                JMButton(submitLabel, kind: .primary, wide: true, tall: true, action: submit)
                    .disabled(busy || (!moving && trimmed.isEmpty))
                if editing {
                    JMButton(confirm ? "Remove it — channels stay, ungrouped" : "Remove category", kind: .ghost, wide: true) {
                        if confirm { onDelete() } else { confirm = true }
                    }
                    .disabled(busy)
                }
                if let error, !error.isEmpty {
                    ErrorLine(error)
                }
            }
        }
    }

    private func submit() {
        if busy { return }
        if !moving && trimmed.isEmpty { return }
        onSave(moving ? value : trimmed)
    }
}

/// Shown when a share asked for a group chat and none was cached, or the
/// cached id is no longer in the list.
struct ShareChannelPickSheet: View {
    var channels: [ThreadItem]
    var onPick: (ThreadItem) -> Void
    var onClose: () -> Void

    var body: some View {
        JMSheet(title: "Send to a group chat", onClose: onClose) {
            if channels.isEmpty {
                Text("No group chats yet. Create one, then share again.")
                    .jmText(.bodySm)
                    .foregroundStyle(Color.jmFgSecondary)
            } else {
                ForEach(channels) { thread in
                    Button {
                        onPick(thread)
                    } label: {
                        Text(thread.name)
                            .jmText(.body)
                            .foregroundStyle(Color.jmFg)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.vertical, JM.Space.s2)
                    }
                    .buttonStyle(JMPlainStyle())
                }
            }
        }
    }
}
