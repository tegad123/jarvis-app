import SwiftUI
import JarvisKit

/// The approvals queue: pending first, decided ones quiet below.
/// Follows frontend/src/screens/Approvals.tsx. Approve and Reject show only
/// as far as the server's can_approve / can_reject allow.
struct ApprovalsScreen: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.jmMenu) private var menu
    @Environment(\.jmAsk) private var ask

    /// Lets the home list's count follow a decision without waiting for its poll.
    var onDecided: () -> Void = {}

    @State private var items: [ApprovalItem]?
    @State private var toReview: [TaskItem] = []
    @State private var problem: LoadProblem?
    @State private var busyID: String?
    @State private var decidedOpen = true

    private var pending: [ApprovalItem] { (items ?? []).filter(\.isPending) }
    private var resolved: [ApprovalItem] { (items ?? []).filter { !$0.isPending } }

    var body: some View {
        VStack(spacing: 0) {
            CFBar(title: "Approvals", onLeading: { menu?() }) {
                CFIconButton(name: .sparkle, label: "Ask Yamin", size: 20, filled: true) { ask?("") }
            }
            ScrollView {
            LazyVStack(alignment: .leading, spacing: 12) {
            Text("Nothing goes out without your say-so")
                .font(CFType.font(14, .regular))
                .foregroundStyle(Color.cfF2)
                .frame(maxWidth: .infinity)
                .padding(.bottom, 2)
            if let problem {
                ErrorState(
                    label: "Approvals unavailable", message: problem.message, detail: problem.detail,
                    stale: !(items ?? []).isEmpty, onRetry: { Task { await load() } })
            }

            if items == nil && problem == nil {
                LoadingLine()
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, JM.Space.s8)
            } else {
                if pending.isEmpty && toReview.isEmpty && problem == nil {
                    EmptyState(icon: .approvals, text: "Nothing waiting on you.")
                }
                if !toReview.isEmpty {
                    Text("Tasks from your texts · \(toReview.count)")
                        .font(CFType.font(14, .medium))
                        .foregroundStyle(Color.cfF2)
                    ForEach(toReview) { task in
                        ReviewTaskCard(
                            task: task, busy: busyID == task.id,
                            onKeep: { Task { await review(task.id, keep: true) } },
                            onDismiss: { Task { await review(task.id, keep: false) } })
                    }
                }
                if !pending.isEmpty {
                    ForEach(pending) { approval in
                        ApprovalCard(
                            approval: approval, busy: busyID == approval.id,
                            onApprove: { Task { await decide(approval.id, approve: true) } },
                            onReject: { Task { await decide(approval.id, approve: false) } })
                    }
                }
                if !resolved.isEmpty {
                    Button {
                        decidedOpen.toggle()
                    } label: {
                        HStack(spacing: 8) {
                            Text("Decided · \(resolved.count)")
                                .font(CFType.font(14, .medium))
                                .foregroundStyle(Color.cfF2)
                            Spacer(minLength: 0)
                            CFIcon(name: .chevronDown, size: 16, weight: 2)
                                .foregroundStyle(Color.cfF2)
                                .rotationEffect(.degrees(decidedOpen ? 0 : -90))
                        }
                        .frame(minHeight: 44)
                    }
                    .buttonStyle(JMPlainStyle())
                    .accessibilityValue(decidedOpen ? "Expanded" : "Collapsed")
                    if decidedOpen {
                        ForEach(resolved) { approval in
                            DecidedRow(approval: approval)
                        }
                    }
                }
            }
            }
            .padding(.horizontal, 16)
            .padding(.top, 8)
            .padding(.bottom, 24)
            .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .background(Color.cfBg.ignoresSafeArea())
        .task { await load() }
    }

    private func load() async {
        do {
            let next = try await model.client.approvals()
            let waiting = (try? await model.client.tasksToReview()) ?? []
            guard !Task.isCancelled else { return }
            items = next
            toReview = waiting
            problem = nil
        } catch {
            guard !Task.isCancelled else { return }
            problem = model.problem(for: error, message: "Yamin could not read the approvals queue.")
        }
    }

    private func decide(_ id: String, approve: Bool) async {
        busyID = id
        problem = nil
        defer { busyID = nil }
        do {
            if let updated = try await model.client.decide(approvalID: id, approve: approve) {
                items = (items ?? []).map { $0.id == id ? updated : $0 }
            } else {
                await load()
            }
            onDecided()
        } catch {
            if let words = model.words(for: error, fallback: "Could not record that decision.") {
                problem = LoadProblem(message: words, detail: nil)
                // Someone else may have decided it; read again rather than guess.
                await reload(keeping: problem)
            }
        }
    }

    private func review(_ id: String, keep: Bool) async {
        busyID = id
        problem = nil
        defer { busyID = nil }
        do {
            try await model.client.reviewTask(id: id, keep: keep)
            toReview.removeAll { $0.id == id }
            onDecided()
        } catch {
            if let words = model.words(for: error, fallback: "Could not record that.") {
                problem = LoadProblem(message: words, detail: nil)
                await reload(keeping: problem)
            }
        }
    }

    /// Reads the queue again without dropping the sentence that says why.
    private func reload(keeping said: LoadProblem?) async {
        guard let fresh = try? await model.client.approvals() else { return }
        items = fresh
        toReview = (try? await model.client.tasksToReview()) ?? toReview
        problem = said
    }
}

// MARK: - ApprovalCard (jm/ApprovalCard)

struct ApprovalCard: View {
    var approval: ApprovalItem
    var busy: Bool
    var onApprove: () -> Void
    var onReject: () -> Void

    private var pending: Bool { approval.isPending }
    private var canApprove: Bool { approval.canApprove != false }
    private var canReject: Bool { approval.canReject != false }

    private var metaIcon: CFIcon.Name {
        let kind = (approval.kind ?? "").lowercased()
        let skill = (approval.skill ?? "").lowercased()
        if kind.contains("config") || skill.contains("digest") || skill.contains("calendar") { return .clock }
        return .mail
    }

    /// A long draft (the message) sits in its own well. Short fields stay in the grid.
    private func isBody(_ key: String, _ value: String) -> Bool {
        let name = key.lowercased()
        if name == "message" || name == "body" || name == "draft" || name == "text" { return true }
        return value.contains("\n")
    }

    var body: some View {
        let fields = approval.fields
        let changes = approval.changes ?? []
        let rows = fields.filter { !isBody($0.key, $0.value.display) }
        let bodies = fields.filter { isBody($0.key, $0.value.display) }
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                CFIcon(name: metaIcon, size: 16)
                    .foregroundStyle(Color.cfF2)
                if let skill = approval.skill, !skill.isEmpty {
                    Text(skill)
                        .font(CFType.font(13, .regular))
                        .foregroundStyle(Color.cfF2)
                        .lineLimit(1)
                }
                Spacer(minLength: 0)
                Text(JarvisTime.relative(approval.ts))
                    .font(CFType.font(13, .regular))
                    .monospacedDigit()
                    .foregroundStyle(Color.cfF2)
                    .fixedSize()
            }

            Text(approval.summary)
                .font(CFType.font(17, .semibold))
                .foregroundStyle(Color.cfFg)
                .fixedSize(horizontal: false, vertical: true)

            if pending, let held = approval.heldReason, !held.isEmpty {
                Text("Held because: \(held)")
                    .jmText(.bodySm)
                    .foregroundStyle(Color.jmFgSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !rows.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(rows.map { FieldRow(key: $0.key, value: $0.value.display) }) { field in
                        HStack(alignment: .firstTextBaseline, spacing: 0) {
                            Text(ApprovalWording.fieldLabel(field.key))
                                .font(CFType.font(14, .regular))
                                .foregroundStyle(Color.cfF2)
                                .frame(width: 64, alignment: .leading)
                            Text(field.value)
                                .font(CFType.font(14, .regular))
                                .foregroundStyle(Color.cfFg)
                                .lineLimit(1)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                }
            }

            ForEach(bodies.map { FieldRow(key: $0.key, value: $0.value.display) }) { field in
                Text(field.value)
                    .font(CFType.font(15, .regular))
                    .foregroundStyle(Color.cfFg)
                    .lineSpacing(4)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 12)
                    .background(Color.cfBg, in: RoundedRectangle(cornerRadius: 12, style: .continuous))
            }

            if !changes.isEmpty {
                ForEach(changes) { change in
                    HStack(spacing: 8) {
                        Text(change.current.display)
                            .font(CFType.font(14, .regular))
                            .strikethrough()
                            .foregroundStyle(Color.cfF2)
                            .accessibilityLabel("From \(change.current.display)")
                        CFIcon(name: .arrowRight, size: 14, weight: 2)
                            .foregroundStyle(Color.cfFg)
                            .accessibilityHidden(true)
                        Text(change.proposed.display)
                            .font(CFType.font(14, .semibold))
                            .foregroundStyle(Color.cfFg)
                            .accessibilityLabel("to \(change.proposed.display)")
                    }
                }
            }

            if pending {
                if let note = ApprovalWording.note(approval) {
                    Text(note)
                        .jmText(.bodySm)
                        .foregroundStyle(Color.jmFgSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if canApprove || canReject {
                    HStack(spacing: 8) {
                        if canReject {
                            Button(action: onReject) {
                                Text("Reject")
                                    .font(CFType.font(15, .semibold))
                                    .foregroundStyle(Color.cfDg)
                                    .frame(maxWidth: .infinity)
                                    .frame(height: 44)
                                    .overlay(Capsule().strokeBorder(Color.cfBd, lineWidth: 1))
                            }
                            .buttonStyle(JMPlainStyle())
                        }
                        if canApprove {
                            Button(action: onApprove) {
                                Text(busy ? "Saving…" : ApprovalWording.approveLabel(approval))
                                    .font(CFType.font(15, .semibold))
                                    .foregroundStyle(Color.cfOn)
                                    .frame(maxWidth: .infinity)
                                    .frame(height: 44)
                                    .background(Color.cfAc, in: Capsule())
                            }
                            .buttonStyle(JMPlainStyle())
                        }
                    }
                    .disabled(busy)
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

/// A task read from the person's texts: Keep puts it on the list, Dismiss archives it.
private struct ReviewTaskCard: View {
    var task: TaskItem
    var busy: Bool
    var onKeep: () -> Void
    var onDismiss: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("From your texts")
                .font(CFType.font(13, .regular))
                .foregroundStyle(Color.cfF2)
            Text(task.title)
                .font(CFType.font(17, .semibold))
                .foregroundStyle(Color.cfFg)
                .fixedSize(horizontal: false, vertical: true)
            if let due = task.dueLabel, !due.isEmpty {
                Text(due)
                    .jmText(.bodySm)
                    .foregroundStyle(Color.jmFgSecondary)
            }
            HStack(spacing: 8) {
                Button(action: onDismiss) {
                    Text("Dismiss")
                        .font(CFType.font(15, .semibold))
                        .foregroundStyle(Color.cfFg)
                        .frame(maxWidth: .infinity)
                        .frame(height: 44)
                        .overlay(Capsule().strokeBorder(Color.cfBd, lineWidth: 1))
                }
                .buttonStyle(JMPlainStyle())
                Button(action: onKeep) {
                    Text(busy ? "Saving…" : "Keep")
                        .font(CFType.font(15, .semibold))
                        .foregroundStyle(Color.cfOn)
                        .frame(maxWidth: .infinity)
                        .frame(height: 44)
                        .background(Color.cfAc, in: Capsule())
                }
                .buttonStyle(JMPlainStyle())
            }
            .disabled(busy)
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Color.cfSf, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
    }
}

/// A decided approval, one line under the disclosure.
private struct DecidedRow: View {
    var approval: ApprovalItem

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            CFIcon(name: approval.status == "expired" ? .clock : .checkCircle, size: 20)
                .foregroundStyle(approval.status == "approved" ? Color.cfOk
                    : approval.status == "expired" ? Color.cfF2 : Color.cfDg)
            VStack(alignment: .leading, spacing: 2) {
                Text(approval.summary)
                    .font(CFType.font(15, .regular))
                    .foregroundStyle(Color.cfFg)
                    .lineLimit(1)
                Text(ApprovalWording.decided(approval))
                    .font(CFType.font(13, .regular))
                    .foregroundStyle(Color.cfF2)
                    .lineLimit(1)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct FieldRow: Identifiable {
    var key: String
    var value: String
    var id: String { key }
}
