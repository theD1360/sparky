/** Helpers for the skills screens. */

export const SOURCE_LABELS = { 'built-in': 'Built-in', server: 'Server', team: 'Team', user: 'Yours' };

/**
 * Splits a SKILL.md into its YAML frontmatter and its markdown body, so the body can be rendered as
 * markdown and the frontmatter shown as plain text. A file without frontmatter has an empty `front`.
 */
export function splitSkillMd(text) {
  const source = typeof text === 'string' ? text : '';
  const match = /^﻿?---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(source);
  if (!match) return { front: '', body: source };
  return { front: match[1], body: source.slice(match[0].length) };
}

/** 1536 -> "1.5 KB". */
export function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(n < 10 * 1024 ? 1 : 0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** `https://github.com/o/r@<40 hex>` -> { url, version: '1a2b3c4' }; a ref without a version has none. */
export function splitSourceRef(ref) {
  const text = typeof ref === 'string' ? ref : '';
  const at = text.lastIndexOf('@');
  if (at <= 0) return { url: text, version: '' };
  const tail = text.slice(at + 1);
  const version = tail.startsWith('sha256:') ? tail.slice(7, 14) : tail.slice(0, 7);
  return { url: text.slice(0, at), version };
}

/**
 * "Built-in" / "Server" / "Uploaded from x.zip" / "Imported from <url> (<commit>)" / "Drafted by Sparky in <chat>"
 * ... for a skill list item. `chatNames` maps a chat id to its title, for the chats a draft came from.
 */
export function originLabel(skill, chatNames = {}) {
  if (!skill) return '';
  if (skill.source === 'team') return skill.team_name ? `Team: ${skill.team_name}` : 'Team';
  if (skill.source !== 'user') return SOURCE_LABELS[skill.source] || skill.source;
  if (skill.origin === 'upload') return skill.source_ref ? `Uploaded from ${skill.source_ref}` : 'Uploaded';
  if (skill.origin === 'editor') return 'Written here';
  if (skill.origin === 'sparky') {
    const title = skill.source_ref ? chatNames[skill.source_ref] : '';
    return title ? `Drafted by Sparky in ${title}` : 'Drafted by Sparky';
  }
  if (skill.origin === 'url') {
    const { url, version } = splitSourceRef(skill.source_ref);
    if (!url) return 'Imported';
    return version ? `Imported from ${url} (${version})` : `Imported from ${url}`;
  }
  return 'Yours';
}

const OVERRIDER = { user: 'your own', team: 'a team', server: 'the server', 'built-in': 'the built-in' };

/**
 * One line saying why a skill is not in Sparky's list although it is switched on, or (for your own
 * skill, given every skill in `all`) which lower skill it replaces; '' when there is nothing to say.
 */
export function skillNote(skill, all = []) {
  if (!skill) return '';
  if (skill.refused) return 'Not used: an admin does not allow replacing a built-in or server skill';
  if (skill.enabled && skill.conflict_with) {
    return `Not used: the ${skill.conflict_with} team has a skill of the same name, and teams are ordered alphabetically`;
  }
  if (skill.enabled && skill.overridden_by) {
    return `Replaced by ${OVERRIDER[skill.overridden_by] || skill.overridden_by} skill of the same name`;
  }
  if (skill.enabled && skill.in_prompt === false) return 'Left out of Sparky’s list: too many skills';
  if (skill.source === 'user' && skill.enabled) {
    const lower = all.find((s) => s.source !== 'user' && s.name === skill.name && s.enabled);
    if (lower) return `Replaces the ${SOURCE_LABELS[lower.source].toLowerCase()} skill of the same name for you`;
  }
  return '';
}

/** The fields of a skill's slash command as the composer lists them. */
export const toSlashItem = (skill) => ({ name: skill.name, description: skill.description, kind: 'skill' });

const hyphenated = (name) => String(name).replace(/_/g, '-');

/**
 * What the composer offers after a slash: the user's usable skills first, then the commands from the
 * server (built-in plan commands and MCP prompts). Commands are shown dashed (`/report-issue`; the
 * server already lists them that way, and an old underscore name is dashed here too), and inserting one
 * inserts the dashed form. The underscore spellings still work when typed, but are not listed. A command
 * whose name is a skill's is left out: the skill wins, as it does when the message is sent. Two prompts
 * the server keeps apart (`foo_bar` and `foo-bar`, which it lists by their real names) stay apart.
 */
export function buildSlashItems(prompts, skills) {
  const usable = (skills || []).filter((s) => s && s.enabled && s.in_prompt !== false);
  const seen = new Set();
  const items = [];
  usable.forEach((s) => {
    if (seen.has(s.name)) return;
    seen.add(s.name);
    items.push(toSlashItem(s));
  });
  const list = (prompts || []).filter((p) => p && p.name);
  const names = list.map((p) => String(p.name));
  list.forEach((p) => {
    const name = String(p.name);
    // an underscore name is shown dashed unless the dashed name is another entry of its own
    const shown = names.includes(hyphenated(name)) && hyphenated(name) !== name ? name : hyphenated(name);
    if (seen.has(shown) || seen.has(hyphenated(name))) return;
    seen.add(shown);
    items.push(shown === p.name ? p : { ...p, name: shown });
  });
  return items;
}
