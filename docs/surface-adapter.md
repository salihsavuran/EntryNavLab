# Synthetic surface interoperability

Use a separate checkout of [Alp's adapter](https://github.com/alpgucuk/entrynav1-surface-adapter/tree/1b9b997f829c0d7c357d66865480ce3e8e3ed9e3) under ignored .lab. On Fedora the host test uses GCC, GNU ld.bfd, make, Bubblewrap, git, tar and coreutils.

    git clone https://github.com/alpgucuk/entrynav1-surface-adapter.git .lab/surface-upstream
    bash scripts/check-surface.sh
    bash scripts/check-surface.sh --arm

The script archives only the pinned revision into disposable storage. The offline sandbox uses the upstream POSIX fix. For an older shallow checkout run `git -C .lab/surface-upstream fetch origin 1b9b997f829c0d7c357d66865480ce3e8e3ed9e3` first. It runs the five-frame generator once and the external backend twice, first with the upstream hash plug-in and then our own sink. FD 3 carries pixels separately from logging. Exact size and cmp detect truncated output even if the adapter exits successfully after a submit error.

The ARM option requires the existing shared-checkout display modules (DS-79–94), toolchain and separate Mesa tree. The captured file is replayed through the original lab GLES2 texture probe in batches 0–2 and 2–4. This verifies bytes after rendering, not real-time streaming. No ILM service, BMW IDs, original assets or vehicle are involved. Next compare against a verified compositor surface with documented pitch.

[Shared result](https://github.com/salihsavuran/EntryNav-Research/issues/4#issuecomment-8156698367)

The runner creates a fresh manifest per run, requires rejection of a partial frame and verifies four full storage digests plus normalized visible RGB. See [comparison and MINI review](https://github.com/salihsavuran/EntryNav-Research/blob/0b396c3/knowledge-base/emulator-comparison.md).
