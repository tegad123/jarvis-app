import UIKit
import SwiftUI
import JarvisKit

/// Hosts the share sheet. The extension stays small: it copies shared items
/// into the App Group container and asks iOS to open Yamin.
@objc(ShareViewController)
final class ShareViewController: UIViewController {
    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .systemBackground
        let sheet = ShareSheetView(
            extensionContext: extensionContext,
            host: self,
            onFinish: { [weak self] in
                self?.extensionContext?.completeRequest(returningItems: nil, completionHandler: nil)
            },
            onCancel: { [weak self] in
                let error = NSError(domain: NSCocoaErrorDomain, code: NSUserCancelledError)
                self?.extensionContext?.cancelRequest(withError: error)
            }
        )
        let host = UIHostingController(rootView: sheet)
        addChild(host)
        host.view.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(host.view)
        NSLayoutConstraint.activate([
            host.view.leadingAnchor.constraint(equalTo: view.leadingAnchor),
            host.view.trailingAnchor.constraint(equalTo: view.trailingAnchor),
            host.view.topAnchor.constraint(equalTo: view.topAnchor),
            host.view.bottomAnchor.constraint(equalTo: view.bottomAnchor),
        ])
        host.didMove(toParent: self)
    }
}
