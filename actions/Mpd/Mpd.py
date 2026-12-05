# Import StreamController modules
from src.backend.PluginManager.ActionCore import ActionCore
from src.backend.PluginManager.EventAssigner import EventAssigner
from src.backend.DeckManagement.InputIdentifier import Input

from loguru import logger as log

# Import python modules
import os
from pathlib import Path
import threading

from PIL import Image, ImageDraw


class MpdCore(ActionCore):
    _instances = []

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._instances.append(self)
        image_format = self.deck_controller.deck.key_image_format()
        (self._iconWidth, self._iconHeight) = image_format['size']
        self._state = None
        self._render_lock = threading.Lock()

    def _get_mpd_state(self):
        return self.plugin_base.mpd_backend.get_state()

    def on_ready(self) -> None:
        self._refresh(force=True)

    def on_update(self) -> None:
        self._refresh(force=True)

    def on_tick(self) -> None:
        self._refresh(force=False)

    def _refresh(self, force: bool = False) -> None:
        pass

    def on_remove(self):
        self._state = None
        if self in self._instances:
            self._instances.remove(self)
        super().on_remove()

    @classmethod
    def global_settings_changed(cls, new_settings):
        for instance in list(cls._instances):
            instance.apply_new_settings(new_settings)

    def apply_new_settings(self, settings):
        pass

    def _prep_image(self) -> tuple[Image.Image, ImageDraw.ImageDraw]:
        image = Image.new("RGB", (self._iconWidth, self._iconHeight), "black")
        return (image, ImageDraw.Draw(image))

    def _render_image(self, content: str, force: bool = False) -> None:
        with self._render_lock:
            if not force and content == self._state:
                return
            self._state = content

            (image, draw) = self._prep_image()
            (width, height) = (self._iconWidth, self._iconHeight)
            allLines = []
            for valueLine in content.splitlines():
                textWidth = draw.textlength(valueLine)
                lines = []
                if textWidth > width:
                    valuePieces = valueLine.split(' ')
                    valuePieceIndex = 0
                    while valuePieceIndex < len(valuePieces):
                        line = valuePieces[valuePieceIndex]
                        valuePieceIndex += 1
                        textWidth = draw.textlength(line)
                        if textWidth > width:
                            lines.append(line)
                            continue
                        while textWidth < width:
                            if valuePieceIndex >= len(valuePieces):
                                lines.append(line)
                                line = ''
                                break
                            if len(line) > 0:
                                line += ' '
                            line += valuePieces[valuePieceIndex]
                            valuePieceIndex += 1
                            textWidth = draw.textlength(line)
                        if len(line) > 0:
                            line = line[:line.rfind(' ')]
                            valuePieceIndex -= 1
                            lines.append(line)
                    normalizedValue = '\n'.join(lines)
                else:
                    normalizedValue = valueLine
                allLines.append(normalizedValue)
            allLinesMerged = '\n'.join(allLines)
            draw.text((width/2, height/2), text=allLinesMerged, fill='white', anchor='mm', align='center')
            self.set_media(image=image)


class MpdProgress(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def _refresh(self, force: bool = False) -> None:
        (mpdcStatus, _) = self._get_mpd_state()
        state = '???'
        if mpdcStatus is not None:
            if set(['elapsed', 'duration', 'song', 'playlistlength']).issubset(mpdcStatus):
                elapsed = float(mpdcStatus["elapsed"])
                duration = float(mpdcStatus["duration"])
                elapsedMinutes = int(elapsed / 60)
                elapsedSeconds = int(elapsed % 60)
                durationMinutes = int(duration / 60)
                durationSeconds = int(duration % 60)
                percent = int((elapsed * 100) / duration) if duration > 0 else 0
                songIndex = int(mpdcStatus['song']) + 1
                playlistLength = int(mpdcStatus['playlistlength'])
                state = '{}:{:>02}\n{}:{:>02}\n{}%\n{} / {}'.format(elapsedMinutes, elapsedSeconds, durationMinutes, durationSeconds, percent, songIndex, playlistLength)
            elif 'state' in mpdcStatus:
                state = f'{mpdcStatus["state"]}'

        with self._render_lock:
            if not force and state == self._state:
                return

            (image, draw) = self._prep_image()
            draw.text((self._iconWidth/2, self._iconHeight/2), text=state, fill='white', anchor='mm', align='center')
            self.set_media(image=image)
            self._state = state


class MpdAlbum(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def _refresh(self, force: bool = False) -> None:
        (_, mpdcCurrentSong) = self._get_mpd_state()
        value = 'album'
        if mpdcCurrentSong is not None and 'album' in mpdcCurrentSong:
            value = mpdcCurrentSong["album"]
        self._render_image(value, force=force)


class MpdArtist(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def _refresh(self, force: bool = False) -> None:
        (_, mpdcCurrentSong) = self._get_mpd_state()
        value = 'artist'
        if mpdcCurrentSong is not None and 'artist' in mpdcCurrentSong:
            value = mpdcCurrentSong["artist"]
        self._render_image(value, force=force)


class MpdArtistAlbum(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def _refresh(self, force: bool = False) -> None:
        (_, mpdcCurrentSong) = self._get_mpd_state()
        value = 'artist\n\nalbum'
        if mpdcCurrentSong is not None and set(['artist', 'album']).issubset(mpdcCurrentSong):
            value = f'{mpdcCurrentSong["artist"]}\n\n{mpdcCurrentSong["album"]}'
        self._render_image(value, force=force)


class MpdSong(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def _refresh(self, force: bool = False) -> None:
        (_, mpdcCurrentSong) = self._get_mpd_state()
        value = 'song'
        if mpdcCurrentSong is not None and set(['track', 'title']).issubset(mpdcCurrentSong):
            value = f'{mpdcCurrentSong["track"]}\n{mpdcCurrentSong["title"]}'
        self._render_image(value, force=force)


class MpdCover(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        settings = self.plugin_base.get_settings() or {}
        self._music_directory = settings.get('music_directory', os.path.join(Path.home(), 'music'))

    def _refresh(self, force: bool = False) -> None:
        (_, mpdcCurrentSong) = self._get_mpd_state()
        path = ''
        if mpdcCurrentSong is not None and 'file' in mpdcCurrentSong:
            basePath = os.path.join(self._music_directory, os.path.dirname(mpdcCurrentSong['file']))
            path = os.path.join(basePath, 'cover.jpg')
            if not os.path.isfile(path):
                path = os.path.join(basePath, 'cover.png')
                if not os.path.isfile(path):
                    path = os.path.join(basePath, 'cover.gif')
                    if not os.path.isfile(path):
                        path = ''

        with self._render_lock:
            if not force and path == self._state:
                return

            (image, draw) = self._prep_image()
            if len(path) > 0:
                with Image.open(path) as cover:
                    image.paste(cover.resize((self._iconWidth, self._iconHeight)))
            else:
                draw.rectangle([self._iconWidth/4, self._iconHeight/4, (3 * self._iconWidth)/4, (3 * self._iconHeight)/4], fill='darkgrey', outline='grey')
                draw.text((self._iconWidth/2, self._iconHeight/2), text='cover', fill='black', anchor='mm', align='center')
            self.set_media(image=image)
            self._state = path

    def apply_new_settings(self, settings):
        self._music_directory = settings.get('music_directory', self._music_directory)
        if self.on_ready_called:
            self._refresh(force=True)


class MpdPlayPause(MpdCore):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.add_event_assigner(EventAssigner(
            id = "simple_action_pressed",
            ui_label = "Pressed",
            default_events = [Input.Key.Events.DOWN],
            callback = self.on_key_down,
        ))

    def render_state(self, state: str, force: bool = True) -> None:
        with self._render_lock:
            if not force and state == self._state:
                return

            (image, draw) = self._prep_image()
            if state == 'play':
                draw.rectangle([self._iconWidth/5, 0, (self._iconWidth/5)*2, self._iconHeight], fill='white', outline='white')
                draw.rectangle([(self._iconWidth/5) * 3, 0, (self._iconWidth/5)*4, self._iconHeight], fill='white', outline='white')
            else:
                draw.polygon([(0, 0), (self._iconWidth, self._iconHeight/2), (0, self._iconHeight)], fill='white', outline='white')
            self.set_media(image=image)
            self._state = state

    def _refresh(self, force: bool = False) -> None:
        (mpdcStatus, _) = self._get_mpd_state()
        state = '???'
        if mpdcStatus is not None and 'state' in mpdcStatus:
            state = mpdcStatus["state"]

        self.render_state(state, force=force)

    def on_key_down(self, data) -> None:
        new_state = self.plugin_base.mpd_backend.toggle_play_pause()
        if new_state is None:
            log.info('Could not toggle MPD playback state')
            return
        self.render_state(new_state, force=False)
