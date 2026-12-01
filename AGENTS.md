# ClueFolio — contributor and AI-agent instructions

## Product intent
Build a trustworthy evidence-audit tool, not a generic AI dashboard. Prioritize traceability, honest uncertainty, privacy, and readable source material.

## UI design rules
- Follow the principles in Apple's Human Interface Guidelines as design principles adapted to the web: purpose, agency, responsibility, familiarity, flexibility, simplicity, and craft.
- Read https://developer.apple.com/design/human-interface-guidelines/ before substantial UI changes.
- Keep content first and controls secondary. Use clear hierarchy, consistent alignment, and progressive disclosure.
- Prefer native system font stacks, restrained semantic color, clear labels, real spacing, and useful empty/loading/error states.
- Avoid generic AI-dashboard patterns: neon gradients, glowing borders, excessive glassmorphism, decorative blobs, random icon grids, meaningless metric cards, oversized hero copy that pushes the task below the fold, and arbitrary pill badges.
- Do not use a visual effect unless it improves hierarchy or feedback. Do not imitate Apple's proprietary UI literally; translate principles into a responsive web interface.
- Use motion sparingly and respect `prefers-reduced-motion`.
- Maintain keyboard access, visible focus, semantic HTML, labels, sufficient contrast, and mobile layouts.
- Every status must explain what was actually checked. Never label an item "verified" if only its URL or DOI metadata was found.

## Before finishing UI work
1. Inspect the page at desktop and mobile widths.
2. Test keyboard navigation and focus order.
3. Test loading, success, empty, error, and oversized-file states.
4. Check text overflow, long URLs, images, and screen-reader labels.
5. Run `python -m pytest -q` and `python -m compileall -q app`.
6. Review every changed screen against the HIG principles above.

## Suggested external agent skill
For a deeper AI-assisted review in OpenCode, the project owner can install the community `apple-design-skill` into the agent workspace:

```bash
npx skills add dickwu/apple-design-skill -a opencode
```

This is an optional third-party skill, not an Apple product or an official Apple-endorsed tool. For Codex, change the target to `-a codex`. Always verify its current installation instructions at https://github.com/dickwu/apple-design-skill.
