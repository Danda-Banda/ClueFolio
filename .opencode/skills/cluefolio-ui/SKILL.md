---
name: cluefolio-ui
description: Design and review ClueFolio's web interface with clear hierarchy, restrained visual language, accessibility, and evidence-first interaction.
---

# ClueFolio UI design skill

Use this skill whenever changing ClueFolio UI, layout, copy, colors, interactions, or responsive behavior.

## Design intent
ClueFolio is an evidence audit tool. The interface should feel calm, precise, trustworthy, and useful for inspecting dense information. It is not a marketing dashboard or an AI chatbot.

## Principles
- Apply the web-relevant principles from Apple's Human Interface Guidelines: purpose, agency, responsibility, familiarity, flexibility, simplicity, and craft.
- Put the user's task and evidence before decorative interface chrome.
- Use progressive disclosure for details; make source evidence and limitations easy to inspect.
- Make state explicit: found metadata, reachable URL, candidate source, unchecked, and human review are distinct statuses.
- Keep one primary action per view and provide recovery paths for errors.
- Adapt layouts to available width, not device labels. Preserve reading order and avoid horizontal overflow.
- Use a restrained semantic palette, system font stack, consistent spacing, and clear typographic hierarchy.
- Respect `prefers-reduced-motion`, keyboard navigation, visible focus, semantic landmarks, and accessible names.
- Small text must remain readable. Aim for WCAG AA contrast (4.5:1 for normal text).

## Anti-patterns to reject
- Neon gradients, glowing outlines, glassmorphism without functional purpose, animated blobs, random icon mosaics.
- Generic SaaS dashboard with meaningless metric cards, gratuitous pills, and empty charts.
- Huge hero sections that push the actual upload task below the fold.
- Multiple competing primary buttons, vague labels, unexplained status colors, fake progress bars.
- Overconfident AI copy such as "verified" when only metadata or a URL was checked.
- Decorative imagery that does not help users understand an audit result.

## Required review before completion
1. State the target user task and the page's main action.
2. Review desktop and narrow mobile layouts.
3. Test upload, loading, success, empty, error, and oversized-file states.
4. Check keyboard access, focus order, semantic labels, and reduced motion.
5. Check long filenames, long URLs, large image counts, and missing metadata.
6. Verify contrast and avoid low-contrast secondary text.
7. Run `python -m compileall -q app`, `python -m pytest -q`, and `node --check app/static/app.js`.
8. Re-read all UI status labels and confirm they describe exactly what the backend measured.

## References
- Apple Human Interface Guidelines: https://developer.apple.com/design/human-interface-guidelines/
- Apple design principles: https://developer.apple.com/design/human-interface-guidelines/design-principles/
- Community Apple Design skill (optional deeper reviewer): https://github.com/dickwu/apple-design-skill
