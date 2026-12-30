// SPDX-FileCopyrightText: 2026 CodeNib Contributors
//
// SPDX-License-Identifier: Apache-2.0

// Sweep a Metal compute kernel over picture sizes on this Mac's GPU.
//
//   swift metal_sweep.swift <kernel.metal> [--function name] [--runs 7]
//                           [--against before.metal] [--sides 512,8192]
//                           [--smallest 64] [--largest 8192] [--repeats n]
//
// The kernel is compiled from its source as it stands, and run on pictures
// from small to large. For each size the time the GPU itself spent is read
// from the command buffer (not the wall clock), over several runs. Beside the
// kernel, a kernel that only copies each pixel is run on the same pictures: it
// does as little as a kernel can with one read and one write, so the two
// together say how much of the time is moving the data and how much is the
// kernel's own work.
//
// With `--against`, the kernel is told beside what it was before a change, at
// two sizes: where a pixel was cheapest and the largest, or `--sides`. Their
// answers are compared first, and one that differs by more than rounding is not
// timed. The two never run back to back: a kernel can leave the GPU slow for a
// second after it, and the other would look slow for that alone. On an M6 one
// took 80 ms by itself and 120 ms right after a heavier one.
//
// Prints one JSON object, read by `sweep.py` beside this file.
// The kernel must take a picture to read at texture 0 and one to write at
// texture 1, and run one thread for each pixel.

import Foundation
import Metal

func fail(_ words: String) -> Never {
    FileHandle.standardError.write(("lens: " + words.split(separator: "\n").prefix(3).joined(separator: " ") + "\n").data(using: .utf8)!)
    exit(2)
}

var file = ""
var wanted = ""
var against = ""
var runs = 7
var smallest = 64
var largest = 8192
var fixed = 0
var asked: [Int] = []
var args = Array(CommandLine.arguments.dropFirst())
while !args.isEmpty {
    let arg = args.removeFirst()
    func value() -> String {
        if args.isEmpty { fail("\(arg) needs a value") }
        return args.removeFirst()
    }
    switch arg {
    case "--function": wanted = value()
    case "--against": against = value()
    case "--sides": asked = value().split(separator: ",").compactMap { Int($0) }
    case "--runs": runs = max(3, Int(value()) ?? 7)
    case "--smallest": smallest = max(8, Int(value()) ?? 64)
    case "--largest": largest = Int(value()) ?? 8192
    case "--repeats": fixed = max(1, Int(value()) ?? 1)
    default: file = arg
    }
}
if file.isEmpty { fail("usage: metal_sweep.swift <kernel.metal> [--function name]") }
guard let source = try? String(contentsOfFile: file, encoding: .utf8) else { fail("cannot read \(file)") }
guard let device = MTLCreateSystemDefaultDevice() else { fail("this Mac has no Metal device") }
guard let queue = device.makeCommandQueue() else { fail("no command queue") }

let helpers = """
#include <metal_stdlib>
using namespace metal;
kernel void codenib_fill(texture2d<float, access::write> dst, uint2 at [[thread_position_in_grid]]) {
    uint h = at.x * 374761393u + at.y * 668265263u;
    h = (h ^ (h >> 13)) * 1274126177u;
    float v = float(h & 0xffffu) / 65535.0;
    dst.write(float4(v, 1.0 - v, v * 0.5, 0.25 + 0.75 * v), at);
}
kernel void codenib_blank(texture2d<float, access::write> dst, uint2 at [[thread_position_in_grid]]) {
    dst.write(float4(as_type<float>(0x7fc00000u)), at);
}
kernel void codenib_copy(texture2d<float, access::read> src, texture2d<float, access::write> dst,
                         uint2 at [[thread_position_in_grid]]) {
    dst.write(src.read(at), at);
}
"""

func library(_ text: String, _ what: String) -> MTLLibrary {
    do { return try device.makeLibrary(source: text, options: nil) } catch {
        fail("\(what) does not compile: \(error.localizedDescription)")
    }
}

let own = library(helpers, "the lens's own kernels")
let theirs = library(source, "the kernel")
if wanted.isEmpty {
    // The first kernel the file declares.
    let found = try! NSRegularExpression(pattern: #"kernel\s+void\s+(\w+)"#)
        .firstMatch(in: source, range: NSRange(source.startIndex..., in: source))
    guard let found, let name = Range(found.range(at: 1), in: source) else { fail("the file declares no kernel") }
    wanted = String(source[name])
}
guard let function = theirs.makeFunction(name: wanted) else { fail("the file has no kernel named \(wanted)") }

func pipeline(_ function: MTLFunction, check: Bool) -> MTLComputePipelineState {
    do {
        var reflection: MTLAutoreleasedComputePipelineReflection?
        let state = try device.makeComputePipelineState(function: function, options: [.bindingInfo], reflection: &reflection)
        if check {
            let textures = (reflection?.bindings ?? []).filter { $0.type == .texture }
            let others = (reflection?.bindings ?? []).filter { $0.type != .texture }
            let reads = textures.first { $0.index == 0 }.map { $0.access == .readOnly } ?? false
            let writes = textures.first { $0.index == 1 }.map { $0.access != .readOnly } ?? false
            if textures.count != 2 || !others.isEmpty || !reads || !writes {
                fail("\(wanted) takes \(textures.count) textures and \(others.count) other arguments; this lens sweeps a kernel that reads texture 0 and writes texture 1")
            }
        }
        return state
    } catch { fail("\(function.name): \(error.localizedDescription)") }
}

let kernel = pipeline(function, check: true)
var before: MTLComputePipelineState? = nil
if !against.isEmpty {
    guard let text = try? String(contentsOfFile: against, encoding: .utf8) else { fail("cannot read \(against)") }
    guard let was = library(text, "the code before the change").makeFunction(name: wanted) else {
        fail("the code before the change has no kernel named \(wanted)")
    }
    before = pipeline(was, check: true)
}
let copy = pipeline(own.makeFunction(name: "codenib_copy")!, check: false)
let fill = pipeline(own.makeFunction(name: "codenib_fill")!, check: false)
let blank = pipeline(own.makeFunction(name: "codenib_blank")!, check: false)

let format = MTLPixelFormat.rgba32Float
let bytesPerPixel = 16

func picture(_ side: Int, high: Int? = nil) -> MTLTexture? {
    let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: format, width: side, height: high ?? side, mipmapped: false)
    d.usage = [.shaderRead, .shaderWrite]
    d.storageMode = .private
    return device.makeTexture(descriptor: d)
}

/// Run a kernel over the whole picture `times` times in one command buffer;
/// the seconds the GPU spent on one of them.
func spent(_ state: MTLComputePipelineState, _ textures: [MTLTexture], side: Int, high: Int? = nil, times: Int) -> Double {
    guard let buffer = queue.makeCommandBuffer(), let pass = buffer.makeComputeCommandEncoder() else { fail("no command buffer") }
    pass.setComputePipelineState(state)
    for (n, texture) in textures.enumerated() { pass.setTexture(texture, index: n) }
    let wide = state.threadExecutionWidth
    let group = MTLSize(width: wide, height: max(1, state.maxTotalThreadsPerThreadgroup / wide), depth: 1)
    for _ in 0..<times { pass.dispatchThreads(MTLSize(width: side, height: high ?? side, depth: 1), threadsPerThreadgroup: group) }
    pass.endEncoding()
    buffer.commit()
    buffer.waitUntilCompleted()
    if let error = buffer.error { fail("the GPU refused a run at \(side)x\(side): \(error.localizedDescription)") }
    return (buffer.gpuEndTime - buffer.gpuStartTime) / Double(times)
}

/// What a kernel leaves in its picture, read back. The picture holds no number
/// before it: a new one may still hold the answer of the kernel run last, and
/// a pixel left unwritten would pass for right.
func answer(_ state: MTLComputePipelineState, _ src: MTLTexture, side: Int, high: Int) -> [Float] {
    let row = side * bytesPerPixel
    guard let dst = picture(side, high: high), let out = device.makeBuffer(length: row * high, options: .storageModeShared)
    else { fail("no room to compare the answers") }
    _ = spent(blank, [dst], side: side, high: high, times: 1)
    _ = spent(state, [src, dst], side: side, high: high, times: 1)
    guard let buffer = queue.makeCommandBuffer(), let pass = buffer.makeBlitCommandEncoder() else { fail("no command buffer") }
    pass.copy(from: dst, sourceSlice: 0, sourceLevel: 0, sourceOrigin: MTLOrigin(x: 0, y: 0, z: 0),
              sourceSize: MTLSize(width: side, height: high, depth: 1),
              to: out, destinationOffset: 0, destinationBytesPerRow: row, destinationBytesPerImage: row * high)
    pass.endEncoding()
    buffer.commit()
    buffer.waitUntilCompleted()
    if let error = buffer.error { fail("the answers could not be read: \(error.localizedDescription)") }
    let values = out.contents().bindMemory(to: Float.self, capacity: side * high * 4)
    return Array(UnsafeBufferPointer(start: values, count: side * high * 4))
}

func three(_ seconds: [Double], per elements: Int) -> [String: Double] {
    let sorted = seconds.sorted()
    let ns = { (s: Double) in (s * 1e9 / Double(elements) * 10000).rounded() / 10000 }
    return ["best": ns(sorted.first!), "median": ns(sorted[sorted.count / 2]), "worst": ns(sorted.last!)]
}

func heat() -> String {
    switch ProcessInfo.processInfo.thermalState {
    case .nominal: return "nominal"
    case .fair: return "fair"
    case .serious: return "serious"
    case .critical: return "critical"
    @unknown default: return "unknown"
    }
}

let heatBefore = heat()
var sides: [Int] = []
var side = Double(smallest)
let most = min(largest, 16384)
// Two pictures at once; keep them well inside what the GPU is advised to hold.
let room = Double(device.recommendedMaxWorkingSetSize) / 4
while Int(side.rounded()) <= most && 2 * side * side * Double(bytesPerPixel) <= room {
    sides.append(Int(side.rounded()))
    side *= 2.0.squareRoot()
}

// The answer comes before the time. `apart` is the largest difference between
// the two answers, `most` the largest number in the one before the change.
var answers: [String: Any]? = nil
var right = true
if let before {
    // Not a square, or a kernel that takes its width for its height would pass;
    // and no whole number of threadgroups either way.
    let (side, high) = (259, 131)
    guard let src = picture(side, high: high) else { fail("no room to compare the answers") }
    _ = spent(fill, [src], side: side, high: high, times: 1)
    var apart: Float = 0
    var most: Float = 0
    var broken = 0
    for (a, b) in zip(answer(before, src, side: side, high: high), answer(kernel, src, side: side, high: high)) {
        if a.isFinite { most = max(most, abs(a)) }
        if a == b || (a.isNaN && b.isNaN) { continue }
        if a.isFinite && b.isFinite { apart = max(apart, abs(a - b)) } else { broken += 1 }
    }
    right = broken == 0 && apart <= 1e-4 * most
    answers = ["apart": Double(apart), "most": Double(most), "broken": broken, "right": right]
}

var points: [[String: Any]] = []

/// As many pixels in each timed buffer whatever the size, so that every size is
/// timed with the GPU at work for as long: a short burst runs on a GPU that has
/// not come up to speed, and would look slow for that alone.
func times(_ elements: Int) -> Int { fixed > 0 ? fixed : min(4096, max(1, 134_217_728 / elements)) }

func measured(_ side: Int, _ body: (MTLTexture, MTLTexture, Int) -> [String: Any]) {
    guard let src = picture(side), let dst = picture(side) else { return }
    _ = spent(fill, [src], side: side, times: 1)
    let elements = side * side
    var point: [String: Any] = ["side": side, "elements": elements, "bytes": 2 * elements * bytesPerPixel, "repeats": times(elements)]
    point.merge(body(src, dst, elements)) { $1 }
    points.append(point)
}

if let before {
    /// A kernel by itself: the GPU rests until what ran before no longer
    /// shows, and the first run only brings it up to speed.
    func alone(_ state: MTLComputePipelineState, _ textures: [MTLTexture], _ side: Int) -> Double {
        usleep(1_500_000)
        let runs = (0..<4).map { _ in spent(state, textures, side: side, times: times(side * side)) }
        return runs.dropFirst().sorted()[1]
    }
    var told = asked.filter { sides.contains($0) }
    if right && told.isEmpty {
        let costs = sides.map { side -> Double in
            guard let src = picture(side), let dst = picture(side) else { return .infinity }
            _ = spent(fill, [src], side: side, times: 1)
            let runs = (0..<4).map { _ in spent(before, [src, dst], side: side, times: times(side * side)) }
            return runs.dropFirst().sorted()[1] / Double(side * side)
        }
        told = Array(Set([sides[costs.indices.min { costs[$0] < costs[$1] }!], sides.last!])).sorted()
    }
    for side in right ? told : [] {
        measured(side) { src, dst, elements in
            var was: [Double] = []
            var mine: [Double] = []
            for run in 0..<runs {
                // One goes first as often as the other: a drift falls on both.
                if run % 2 == 0 { was.append(alone(before, [src, dst], side)) }
                mine.append(alone(kernel, [src, dst], side))
                if run % 2 == 1 { was.append(alone(before, [src, dst], side)) }
            }
            let plain = [alone(copy, [src, dst], side)]
            return [
                "ns": three(mine, per: elements), "copy_ns": three(plain, per: elements), "before_ns": three(was, per: elements),
                // Each run of the one beside the run of the other next to it, in seconds.
                "turns": zip(was, mine).map { [$0, $1] },
            ]
        }
    }
} else {
    for side in sides {
        measured(side) { src, dst, elements in
            var mine: [Double] = []
            var plain: [Double] = []
            for run in 0..<(runs + 2) {
                let a = spent(kernel, [src, dst], side: side, times: times(elements))
                let b = spent(copy, [src, dst], side: side, times: times(elements))
                if run >= 2 { mine.append(a); plain.append(b) } // the first two warm up
            }
            return ["ns": three(mine, per: elements), "copy_ns": three(plain, per: elements)]
        }
    }
}

func sysctl(_ name: String) -> String {
    var size = 0
    sysctlbyname(name, nil, &size, nil, 0)
    var value = [CChar](repeating: 0, count: max(size, 1))
    sysctlbyname(name, &value, &size, nil, 0)
    return String(cString: value)
}

let os = ProcessInfo.processInfo.operatingSystemVersion
var result: [String: Any] = [
    "schema": "codenib.sweep/1",
    "kernel": wanted,
    "chip": device.name,
    "over": "picture size",
    "element": "pixel",
    "bytes_per_element": 2 * bytesPerPixel,
    "runs": runs,
    "environment": [
        "os": "macOS \(os.majorVersion).\(os.minorVersion).\(os.patchVersion)",
        "cpu": sysctl("machdep.cpu.brand_string"),
        "memory": "\(ProcessInfo.processInfo.physicalMemory / (1 << 30)) GB",
        "heat": heatBefore == heat() ? heatBefore : "\(heatBefore) to \(heat())",
        "low power": ProcessInfo.processInfo.isLowPowerModeEnabled ? "on" : "off",
        "format": "rgba32Float",
    ],
    "tool": "CodeNib size sweep: GPU time of each command buffer, \(runs) runs after a warm-up",
    "points": points,
]
if let answers { result["answers"] = answers }
let data = try! JSONSerialization.data(withJSONObject: result, options: [.prettyPrinted, .sortedKeys])
FileHandle.standardOutput.write(data)
FileHandle.standardOutput.write("\n".data(using: .utf8)!)
