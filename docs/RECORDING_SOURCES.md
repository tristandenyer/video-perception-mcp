# Meeting and recording products

How to give your agent a recording from the tools people use every day. There are two
ways in:

- **Paste a link.** Works for YouTube, Loom, Google Drive and Dropbox.
- **Give a file.** Works for everything else: download the recording, then give the agent
  its path. Files are readable from Movies, Videos, Downloads, Desktop and Documents/Zoom by
  default. To use another folder, add it to `VIDEO_PERCEPTION_ALLOWED_ROOTS`.

Links only work when the owner lets viewers download the video. The server checks that
setting first and refuses the link when downloads are off. No logins, cookies or passwords
are used.

| Product | Paste a link? | What to do |
|---|---|---|
| [YouTube](#youtube) | Yes | Paste the video link. |
| [Loom](#loom) | Yes | Paste the share link. The owner must allow downloads. |
| [Google Drive and Google Meet](#google-drive-and-google-meet) | Yes | Share as "Anyone with the link", with downloading allowed, and paste the link. |
| [Dropbox](#dropbox) | Yes | Paste the file's share link. Downloads must be allowed. |
| [Zoom](#zoom) | No | Local recordings work automatically. Download cloud recordings first. |
| [Microsoft Teams](#microsoft-teams) | No | Download the recording from OneDrive or SharePoint. OneDrive links need a sign-in, so they are not supported. |
| [Vimeo](#vimeo) | No | Use Vimeo's Download button, then give the file. |
| [Webex](#webex) | No | Download the recording from your Webex site. |
| [Wistia, Vidyard](#wistia-and-vidyard) | No | Download from your account, then give the file. |
| [Fathom, Gong, Grain, tl;dv, Otter, Riverside](#ai-notetakers-and-recording-studios) | No | Use the product's download option, then give the file. |
| [TikTok, Instagram](#tiktok-and-instagram) | No | Save with the app's download button, then give the file. |

## YouTube

Paste a public video link (`youtube.com/watch?v=…`, `youtu.be/…`, or a Shorts link).
Private, members-only, age-restricted and paid videos are not supported. Published or
automatic captions are used when they exist.

## Loom

Paste the share link (`loom.com/share/…`). It works when the owner has left "allow
downloads" on for the video. If the server
says downloads are off, ask the owner to turn them on or to send the file. Password-protected
and workspace-only Looms are refused. Loom's transcript is used when Loom provides one;
otherwise ask the agent to transcribe locally.

## Google Drive and Google Meet

Google Meet saves recordings to the organizer's Google Drive, in a folder called **Meet
Recordings**. To use one, or any other video in Drive:

1. In Drive, open **Share** and set General access to **Anyone with the link**.
2. Make sure viewers are allowed to download. If the owner turned that off, the server
   refuses the file.
3. Paste the link (`drive.google.com/file/d/…`).

Some company accounts don't allow sharing outside the company. In that case, download the
file from Drive and give the agent its path. Folders are not supported, only single files.

## Dropbox

1. In Dropbox, open **Share** on the video file and copy the link
   (`dropbox.com/scl/fi/…?rlkey=…`). Keep the whole link, including `rlkey`.
2. Make sure downloads are allowed on the link. On paid plans the owner can turn them off,
   and the server then refuses the link.
3. Paste the link.

Only the original file is downloaded, never Dropbox's playback stream. Folders,
password-protected links and direct `dropboxusercontent.com` links are not supported.

## Zoom

- **Local recordings** are saved to `Documents/Zoom` by default, which the server can read.
  Ask the agent to inspect the `.mp4` inside the meeting's folder. On macOS, allow access to
  the Documents folder if asked.
- **Cloud recordings:** sign in to the Zoom web portal, open **Recordings**, and download the
  MP4. Then give the agent the file.

Zoom share links are not supported yet.

## Microsoft Teams

Teams saves meeting recordings to OneDrive (for regular meetings) or SharePoint (for channel
meetings). Open the recording there and use **Download**, if your organization allows it,
then give the agent the file. Teams links need a company sign-in, so they can't be pasted.

## Vimeo

Vimeo only lets signed-in viewers download, so Vimeo links are not supported. If the owner
allows downloads, use the **Download** button on the video page, then give the agent the
file. For your own videos, download them from your Vimeo library.

## Webex

Hosts can download recordings from their Webex site under **Recordings**. If the host allows
it, attendees can download from the recording link. Then give the agent the file.

## Wistia and Vidyard

Download the video from your Wistia or Vidyard account, then give the agent the file.

## AI notetakers and recording studios

Fathom, Gong, Grain, tl;dv, Otter and Riverside each have their own way to download a
recording, usually on the recording's page or in your library. Download the video (MP4),
then give the agent the file. Some plans or admin settings turn downloads off.

## TikTok and Instagram

Save the video with the app's own download button, then give the agent the file. The server
does not download from these apps itself, because their terms forbid automated downloading.

## What to ask once it's in

```text
Inspect ~/Downloads/design-review.mp4 and give me the descriptive transcript.
Turn every "change this" into a ticket with the timestamp and what was on screen.
```

See the [README](../README.md#use-cases) for more ideas, and
[TROUBLESHOOTING.md](TROUBLESHOOTING.md) if a link or file is refused.
