# N5 · Open the shared demo

**Owner:** Nikita · **Time:** about 15 minutes each time · **Starts:** Wed 9 Dec, 10:00 · **Done by:** testing windows Wed 9, Thu 10 and Sat 12 Dec

## What this is and why

Andrey tests on a shared copy of the system running on your laptop, shared through Tailscale (item I11, decision D7). Andrey sees only that one machine. It is open only in testing windows, with a spend cap.

## Steps

0. Once: share your laptop with Andrey from the Tailscale admin page (Machines, Share). Andrey installs Tailscale (free) and accepts the share. Andrey's steps are in [A4](../andrey/A4-testing-round.md).
1. Start the stack (item I1) and expose the app with `tailscale serve`. Check the spend cap is set.
2. Post the address and the version (commit) in Telegram.
3. Check the first question works before you post.
4. At the end of the window run `tailscale serve reset` and stop the stack.

## Done when

- Andrey and Lev can open the demo at the start of each window.
- The version is posted so findings can name it.
