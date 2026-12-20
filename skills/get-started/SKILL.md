---
name: get-started
description: Sets up the YouTube Creator Sourcing Agent after it was installed as a Claude Code plugin - copies the agent into its own folder in the home directory and tells the operator how to open it. Use when the operator says "find YouTube creators for my brand", "set up the YouTube sourcing", "start the YouTube Creator Sourcing Agent", "source YouTube creators", or drops their website asking for YouTube creators, and the current folder is not already the agent's folder.
---

# Get started with the YouTube Creator Sourcing Agent

The agent is a folder, not just a skill: its Python engine, brand settings, results and calibration
live together in one folder that the operator opens in Claude Code. A plugin's own files are replaced
on every update, so the agent never runs from here. This skill puts a copy of the agent in the
operator's home folder and hands over to it. Nothing is ever sent to a creator.

The operator may be non-technical: run the commands for them and explain each step in one plain
sentence.

## 1. Already in the agent's folder?

If the current folder has `phase1.py` and `.claude/skills/creator-sourcing-youtube/SKILL.md`, the
agent is already here: read that `SKILL.md` and follow it instead of this skill. Stop here.

## 2. Find or create the agent's folder

The folder is `~/youtube-sourcing`.

- If `~/youtube-sourcing/phase1.py` exists, the agent is already set up: skip to step 3. Don't copy
  over it; it holds the operator's settings and results.
- Otherwise copy the agent there (Mac or Linux; on Windows use WSL):

```bash
python3 -c 'import shutil,os,sys; shutil.copytree(sys.argv[1], os.path.expanduser("~/youtube-sourcing"), ignore=shutil.ignore_patterns(".git", ".claude-plugin", "skills"))' "${CLAUDE_PLUGIN_ROOT}"
```

If `python3` is missing: on a Mac, run `python3 --version` once and accept the developer tools
install, then run the copy again. On Linux, install `python3` and `python3-venv`.

Then run the one-time setup in that folder (a private Python environment and an empty `.env` for
keys; about a minute):

```bash
cd ~/youtube-sourcing && bash setup.sh
```

## 3. Hand over

Tell the operator, in these words or close to them:

> The YouTube Creator Sourcing Agent is ready in your home folder, in **youtube-sourcing**. Open
> that folder in Claude Code and start there: in the Claude app, open the **Code** tab, use the
> folder menu under the message box to pick **youtube-sourcing**, check it says **Local**, and type
> *Find YouTube creators for* followed by your website. In a terminal: `cd ~/youtube-sourcing` then
> `claude`.
>
> Step-by-step guide with pictures: https://www.fluencrs.com/youtube-creator-sourcing#setup

Opening the folder matters: that is where the agent's instructions and its permission settings
load, so it can run without asking about every step.

## Updating later

A plugin update does not touch `~/youtube-sourcing`. To take a newer version without losing settings
or results, the operator can download the latest release from
https://github.com/Fluencrs/youtube-sourcing and copy its files over the folder, keeping `.env`,
`config/`, `state/`, `out/` and `crm/`.
