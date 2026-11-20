// meetrec-audiotap : capte le son du système (Teams, Zoom, Meet…) avec ScreenCaptureKit (macOS 13+)
// et l'écrit sur la sortie standard en PCM 16 bits little-endian, mono, 16 kHz.
// Demande l'autorisation « Enregistrement de l'écran et du son système » au premier lancement.
// Codes de sortie : 0 arrêt demandé, 2 autorisation refusée ou aucun écran, 3 erreur de capture.
import Foundation
import ScreenCaptureKit
import CoreMedia
import AVFoundation

let sampleRate = 16_000

func fail(_ message: String, code: Int32) -> Never {
    FileHandle.standardError.write((message + "\n").data(using: .utf8)!)
    exit(code)
}

final class Tap: NSObject, SCStreamOutput, SCStreamDelegate {
    private var stream: SCStream?
    private let queue = DispatchQueue(label: "meetrec.audiotap")
    private let out = FileHandle.standardOutput

    func start() async {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            guard let display = content.displays.first else { fail("aucun écran disponible", code: 2) }
            let filter = SCContentFilter(display: display, excludingApplications: [], exceptingWindows: [])
            let config = SCStreamConfiguration()
            config.capturesAudio = true
            config.excludesCurrentProcessAudio = true
            config.sampleRate = sampleRate
            config.channelCount = 1
            // L'image n'est pas utilisée : le plus petit format, une image par seconde
            config.width = 2
            config.height = 2
            config.minimumFrameInterval = CMTime(value: 1, timescale: 1)
            let stream = SCStream(filter: filter, configuration: config, delegate: self)
            try stream.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)
            try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
            try await stream.startCapture()
            self.stream = stream
        } catch {
            let text = String(describing: error)
            // -3801 : autorisation d'enregistrement de l'écran refusée
            if text.contains("3801") || text.lowercased().contains("declined") || text.lowercased().contains("not authorized") {
                fail("autorisation « Enregistrement de l'écran » refusée (Réglages Système → Confidentialité)", code: 2)
            }
            fail("capture du son impossible : \(text)", code: 3)
        }
    }

    func stop() {
        stream?.stopCapture { _ in exit(0) }
        DispatchQueue.global().asyncAfter(deadline: .now() + 2) { exit(0) }
    }

    /// Copie le tampon reçu dans un AVAudioPCMBuffer (Float32 non entrelacé), puis le convertit en Int16 mono.
    private func pcm(from sampleBuffer: CMSampleBuffer) -> AVAudioPCMBuffer? {
        guard let description = sampleBuffer.formatDescription,
              let asbd = description.audioStreamBasicDescription,
              let format = AVAudioFormat(standardFormatWithSampleRate: asbd.mSampleRate, channels: asbd.mChannelsPerFrame)
        else { return nil }
        let frames = AVAudioFrameCount(sampleBuffer.numSamples)
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames) else { return nil }
        buffer.frameLength = frames
        let status = CMSampleBufferCopyPCMDataIntoAudioBufferList(
            sampleBuffer, at: 0, frameCount: Int32(frames), into: buffer.mutableAudioBufferList)
        return status == noErr ? buffer : nil
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sampleBuffer.isValid, sampleBuffer.numSamples > 0,
              let buffer = pcm(from: sampleBuffer), let channels = buffer.floatChannelData else { return }
        let frames = Int(buffer.frameLength)
        let count = Int(buffer.format.channelCount)
        var pcm16 = [Int16](repeating: 0, count: frames)
        for frame in 0..<frames {
            var sum: Float = 0
            for channel in 0..<count { sum += channels[channel][frame] }   // moyenne de tous les canaux
            pcm16[frame] = Int16(max(-1, min(1, sum / Float(count))) * 32767)
        }
        pcm16.withUnsafeBufferPointer { out.write(Data(buffer: $0)) }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fail("capture interrompue : \(error)", code: 3)
    }
}

let tap = Tap()
signal(SIGTERM, SIG_IGN)
signal(SIGINT, SIG_IGN)
let termination = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
termination.setEventHandler { tap.stop() }
termination.resume()
let interruption = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
interruption.setEventHandler { tap.stop() }
interruption.resume()
Task { await tap.start() }
RunLoop.main.run()
