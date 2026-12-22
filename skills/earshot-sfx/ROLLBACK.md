# earshot ROLLBACK (any machine)

What was added (nothing else on the machine was changed):
- ~/ai/tools/earshot/ : the uv venv (venv/), install.sh, INSTALLED_FROM, smoke/ renders, this file. About 400 MB.
- Pin: Leonxlnx/earshot tag v1.0.0, commit 7a7f7c5c70d4a763a1eca4b3666af7c77e313f97 (MIT). Base install only: no listening add-on, no torch, no models.
- The repo skill skills/earshot-sfx in MohabMohie/video-producer (PR on ChaosEngine/earshot-sfx-skill). Revert that PR to remove it.

Remove the install (frees about 400 MB). Run the delete-check first, then, with the owner's yes:
    python3 <chaosengine-bot-entry>/ce_user.py tool delete-check ~/ai/tools/earshot
    rm -r ~/ai/tools/earshot
Nothing else points at it except EARSHOT_HOME / EARSHOT_BIN, if someone exported them.

Reinstall: bash skills/earshot-sfx/scripts/install_earshot.sh (as a gpusched cpu job). Upgrade: change PIN_TAG and PIN_COMMIT in
install_earshot.sh, earshot_sfx.py and docs/setup/dependencies.json together, and re-run the A/B and tests (hard rule: no replacing a verified pin without a passing A/B).
