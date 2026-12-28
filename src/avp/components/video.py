from PIL import Image, ImageOps
from PyQt6 import QtWidgets
import os
import subprocess
import logging

from ..core import Core
from ..libcomponent import BaseComponent
from ..toolkit import connectWidget
from ..toolkit.frame import BlankFrame, scale
from ..toolkit.ffmpeg import openPipe, closePipe, testAudioStream, FfmpegVideo

log = logging.getLogger(__name__)


class Component(BaseComponent):
    name = "Video"
    version = "1.0.0"

    def widget(self, *args):
        self.videoPath = ""
        self.badAudio = False
        self.x = 0
        self.y = 0
        self.loopVideo = False
        self.chunkSize = 4 * self.width * self.height
        self.previewFrame = {resolution: None for resolution in Core.resolutions}
        self.changedOptions = True
        super().widget(*args)
        self._image = BlankFrame(self.width, self.height)
        self.page.pushButton_video.clicked.connect(self.pickVideo)
        self.trackWidgets(
            {
                "videoPath": self.page.lineEdit_video,
                "loopVideo": self.page.checkBox_loop,
                "useAudio": self.page.checkBox_useAudio,
                "scale": self.page.spinBox_scale,
                "volume": self.page.spinBox_volume,
                "xPosition": self.page.spinBox_x,
                "yPosition": self.page.spinBox_y,
                "seekTime": self.page.spinBox_seekTime,
            },
            presetNames={
                "videoPath": "video",
                "loopVideo": "loop",
                "xPosition": "x",
                "yPosition": "y",
            },
            relativeWidgets=[
                "xPosition",
                "yPosition",
            ],
        )

        # Invalidate cached preview frames when user changes settings
        for attr in self._trackedWidgets:
            if attr in ["useAudio", "volume", "loopVideo"]:
                continue
            connectWidget(self._trackedWidgets[attr], lambda: self.changed())

    def changed(self):
        self.changedOptions = True
        for key in self.previewFrame:
            self.previewFrame[key] = None

    def update(self):
        if self.page.checkBox_useAudio.isChecked():
            self.page.label_volume.setEnabled(True)
            self.page.spinBox_volume.setEnabled(True)
        else:
            self.page.label_volume.setEnabled(False)
            self.page.spinBox_volume.setEnabled(False)

    def previewRender(self):
        def reusePreviewFrame():
            log.debug("Video #%s is reusing old preview frame", self.compPos)
            return self.previewFrame[res]

        self.changedOptions = False
        res = f"{self.width}x{self.height}"
        changedSize = self.updateChunksize()
        if changedSize and not self.changedOptions:
            if self.previewFrame[res] is not None:
                return reusePreviewFrame()

        if (
            not changedSize
            and not self.changedOptions
            and self.previewFrame[res] is not None
        ):
            return reusePreviewFrame()

        if self.previewFrame[res] is None:
            for frame_ in self.previewFrame.values():
                if frame_ is not None:
                    self.previewFrame[res] = ImageOps.fit(
                        frame_,
                        (
                            self.width,
                            self.height,
                        ),
                        Image.Resampling.LANCZOS,
                    )
                    log.debug(
                        "Video #%s resized an existing preview frame instead of using FFmpeg."
                    )
                    return self.previewFrame[res]

        frame = self.getPreviewFrame(self.width, self.height)
        if frame is None:
            return BlankFrame(self.width, self.height)
        self.previewFrame[res] = frame
        return frame

    def properties(self):
        props = []
        outputFile = None
        if hasattr(self.loader, "lineEdit_outputFile"):
            # check only happens in GUI mode
            outputFile = self.loader.lineEdit_outputFile.text()

        if not self.videoPath:
            self.lockError("There is no video selected.")
        elif not os.path.exists(self.videoPath):
            self.lockError("The video selected does not exist!")
        elif outputFile and os.path.realpath(self.videoPath) == os.path.realpath(
            outputFile
        ):
            self.lockError("Input and output paths match.")

        if self.useAudio:
            props.append("audio")
            if not testAudioStream(self.videoPath) and self.error() is None:
                self.lockError("Could not identify an audio stream in this video.")

        return props

    def audio(self):
        params = {}
        if self.volume != 1.0:
            params["volume"] = "=%s:replaygain_noclip=0" % str(self.volume)
        return (self.videoPath, params)

    def preFrameRender(self, **kwargs):
        super().preFrameRender(**kwargs)
        self.updateChunksize()
        self.video = (
            FfmpegVideo(
                inputPath=self.videoPath,
                filter_=self.makeFfmpegFilter(),
                width=self.width,
                height=self.height,
                chunkSize=self.chunkSize,
                frameRate=int(self.core.settings.value("outputFrameRate")),
                parent=self.loader,
                loopVideo=self.loopVideo,
                component=self,
            )
            if os.path.exists(self.videoPath)
            else None
        )

    def frameRender(self, frameNo):
        if FfmpegVideo.threadError is not None:
            raise FfmpegVideo.threadError
        return self.finalizeFrame(self.video.frame(frameNo))

    def postFrameRender(self):
        self.video.stop()

    def pickVideo(self):
        imgDir = self.core.settings.value("componentDir", os.path.expanduser("~"))
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.page,
            "Choose Video",
            imgDir,
            "Video Files (%s)" % " ".join(self.core.videoFormats),
        )
        if filename:
            self.core.settings.setValue("componentDir", os.path.dirname(filename))
            self.mergeUndo = False
            self.page.lineEdit_video.setText(filename)
            self.mergeUndo = True

    def getPreviewFrame(self, width, height):
        if not self.videoPath or not os.path.exists(self.videoPath):
            return

        command = [
            self.core.FFMPEG_BIN,
            "-i",
            self.videoPath,
            "-f",
            "image2pipe",
            "-pix_fmt",
            "rgba",
            "-codec:v",
            "rawvideo",
            "-ss",
            str(self.seekTime),
            "-frames:v",
            "1",
            *self.makeFfmpegFilter(),
            "-",
        ]

        if self.core.logEnabled:
            logFilename = os.path.join(
                self.core.logDir, "preview_%s.log" % str(self.compPos)
            )
            log.debug("Creating ffmpeg process (log at %s)", logFilename)
            with open(logFilename, "w") as logf:
                logf.write(" ".join(command) + "\n\n")
            with open(logFilename, "a") as logf:
                pipe = openPipe(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=logf,
                    bufsize=10**8,
                )
        else:
            pipe = openPipe(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=10**8,
            )

        byteFrame = pipe.stdout.read(self.chunkSize)
        closePipe(pipe)

        frame = self.finalizeFrame(byteFrame)
        return frame

    def makeFfmpegFilter(self):
        return [
            "-filter_complex",
            "[0:v] scale=%s:%s" % scale(self.scale, self.width, self.height, str),
        ]

    def updateChunksize(self):
        if self.scale != 100:
            width, height = scale(self.scale, self.width, self.height, int)
        else:
            width, height = self.width, self.height
        oldChunkSize = int(self.chunkSize)
        self.chunkSize = 4 * width * height
        return self.chunkSize != oldChunkSize

    def command(self, arg):
        if "=" in arg:
            key, arg = arg.split("=", 1)
            if key == "path" and os.path.exists(arg):
                if "*%s" % os.path.splitext(arg)[1] in self.core.videoFormats:
                    self.page.lineEdit_video.setText(arg)
                    self.page.spinBox_scale.setValue(100)
                    self.page.checkBox_loop.setChecked(True)
                    return
                else:
                    print("Not a supported video format")
                    quit(1)
        elif arg == "audio":
            if not self.page.lineEdit_video.text():
                print("'audio' option must follow a video selection")
                quit(1)
            self.page.checkBox_useAudio.setChecked(True)
            return
        super().command(arg)

    def commandHelp(self):
        print("Load a video:\n    path=/filepath/to/video.mp4")
        print("Using audio:\n    path=/filepath/to/video.mp4 audio")

    def finalizeFrame(self, imageData):
        try:
            if self.scale == 100:
                image = Image.frombytes("RGBA", (self.width, self.height), imageData)
            else:
                image = Image.frombytes(
                    "RGBA",
                    scale(self.scale, self.width, self.height, int),
                    imageData,
                )
            self._image = image
        except ValueError:
            # use last good frame
            log.debug(
                "Could not finalize frame from FFmpeg. Chunksize is likely wrong."
            )
            image = self._image

        if self.scale != 100 or self.xPosition != 0 or self.yPosition != 0:
            frame = BlankFrame(self.width, self.height)
            frame.paste(image, box=(self.xPosition, self.yPosition))
        else:
            frame = image
        return frame
