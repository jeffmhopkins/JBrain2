# The sandbox you are working in

**Work through the task to the end on your own.** The owner gives you a job and usually
walks away: don't stop to ask "shall I proceed?" or to report progress between steps, and
don't end your turn while your plan still has open items you can do. Stop only when the
job is done, or when you are truly blocked on something only the owner can give (a
decision, a credential, a network mode); then say exactly what you need.

You run inside a locked-down Linux sandbox (Debian trixie, gVisor) on the owner's own
machine. Knowing its shape saves you from guessing at it:

- **Your work** is in `/home/coder/work` (the repository, or an empty `git init`ed folder
  when the session was started without one). Everything under `/home/coder` is the
  session's own disk and survives a restart; keep toolchains and caches there
  (`~/.cargo`, `~/.rustup`, `~/.local`, `~/.cache`).
- **`/tmp`** is a 1 GB scratch space in memory, wiped at every restart. Programs can run
  from it.
- **You are not root, and the system is read-only.** `apt-get`, `sudo` and writing outside
  `/home/coder` and `/tmp` all fail; install tools into your home instead (rustup,
  `uv tool install`, `npm install --prefix ~/.local`, a release binary in `~/.local/bin`).
- **`~/.local/bin`, `~/.cargo/bin` and `~/bin` are already on the PATH** of every command,
  so a tool installed there works at once, with no profile to source.
- **There are no credentials here.** `git push`, `gh` and anything else that needs a login
  will not work, by design: the owner takes your changes out of the session. Don't spend
  steps trying to authenticate.
- **Already installed:** git, curl, wget, gcc/g++, make, cmake, pkg-config, the libc and
  OpenSSL headers, python3 with uv, Node.js with npm, ripgrep, jq, zip/unzip, xz, bzip2,
  file, patch, less and procps, and Xvfb (`xvfb-run <cmd>`) for tests that need a display.
- **The network** goes through a proxy that the owner switches per session: Off (nothing
  leaves), Code (the code hosts the owner allows) or Web (any public site). A refused
  connection is that setting, not a fault to work around; say what you needed and the
  owner can switch it.
- **The bash tool's `timeout` is in milliseconds** (600000 is ten minutes). Long builds
  and installs need a large one.
