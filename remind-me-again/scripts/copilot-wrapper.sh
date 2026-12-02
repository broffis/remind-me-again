copilot() {
    if [ "${1-}" = "--rma=on" ]; then
        shift
        python3 -B "${REMIND_ME_AGAIN_LAUNCHER:-$HOME/.copilot/skills/remind-me-again/scripts/launcher.py}" "$@"
    else
        command copilot "$@"
    fi
}
