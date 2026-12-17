const COPIED_FOR_MS = 2000;

export async function copyFrom(button, root = document) {
    const target = root.getElementById(button.dataset.copyTarget);
    // Keep the original label, so a second click within the timeout doesn't
    // make "Copied" stick.
    button.dataset.label ??= button.textContent;
    clearTimeout(button.resetTimer);
    try {
        await navigator.clipboard.writeText(target.textContent.trim());
        button.textContent = 'Copied';
    } catch {
        // Clipboard access can be denied; select the text so it can be copied by hand.
        root.getSelection().selectAllChildren(target);
        button.textContent = 'Selected, copy it';
    }
    button.resetTimer = setTimeout(() => {
        button.textContent = button.dataset.label;
    }, COPIED_FOR_MS);
}

export function enhance(root) {
    root.querySelectorAll('button[data-copy-target]').forEach(button => {
        button.addEventListener('click', () => copyFrom(button, root));
    });
}

// Module scripts run after the document is parsed.
enhance(document);
