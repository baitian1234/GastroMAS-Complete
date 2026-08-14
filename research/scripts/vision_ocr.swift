import AppKit
import Foundation
import Vision

struct OCRResult: Encodable {
    let path: String
    let text: String
    let error: String?
}

func recognizeText(at path: String) throws -> String {
    let url = URL(fileURLWithPath: path)
    guard let image = NSImage(contentsOf: url) else {
        throw NSError(domain: "VisionOCR", code: 1, userInfo: [NSLocalizedDescriptionKey: "Cannot load image"])
    }

    var rect = CGRect(origin: .zero, size: image.size)
    guard let cgImage = image.cgImage(forProposedRect: &rect, context: nil, hints: nil) else {
        throw NSError(domain: "VisionOCR", code: 2, userInfo: [NSLocalizedDescriptionKey: "Cannot create CGImage"])
    }

    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = true
    request.recognitionLanguages = ["zh-Hans", "en-US"]

    let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
    try handler.perform([request])

    let lines = (request.results ?? []).compactMap { observation in
        observation.topCandidates(1).first?.string
    }
    return lines.joined(separator: "\n")
}

var paths: [String] = []
var outputPath: String?
var index = 1
while index < CommandLine.arguments.count {
    let arg = CommandLine.arguments[index]
    if arg == "--path-list" {
        index += 1
        let listPath = CommandLine.arguments[index]
        let content = try String(contentsOfFile: listPath, encoding: .utf8)
        paths.append(contentsOf: content.split(whereSeparator: \.isNewline).map(String.init))
    } else if arg == "--out" {
        index += 1
        outputPath = CommandLine.arguments[index]
    } else {
        paths.append(arg)
    }
    index += 1
}

let encoder = JSONEncoder()
encoder.outputFormatting = [.withoutEscapingSlashes]

let outputHandle: FileHandle
if let outputPath {
    FileManager.default.createFile(atPath: outputPath, contents: nil)
    outputHandle = try FileHandle(forWritingTo: URL(fileURLWithPath: outputPath))
} else {
    outputHandle = FileHandle.standardOutput
}

for path in paths {
    let result: OCRResult
    do {
        result = OCRResult(path: path, text: try recognizeText(at: path), error: nil)
    } catch {
        result = OCRResult(path: path, text: "", error: error.localizedDescription)
    }

    let data = try encoder.encode(result)
    outputHandle.write(data)
    outputHandle.write(Data("\n".utf8))
}
