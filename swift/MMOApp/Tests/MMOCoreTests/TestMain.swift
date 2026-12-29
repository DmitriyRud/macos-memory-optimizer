import Foundation

struct TestFailure: Error, CustomStringConvertible {
    let message: String
    let file: String
    let line: Int

    var description: String {
        "\(URL(fileURLWithPath: file).lastPathComponent):\(line): \(message)"
    }
}

func expect(_ condition: @autoclosure () throws -> Bool, _ message: String = "Assertion failed", file: String = #file, line: Int = #line) throws {
    if try !condition() {
        throw TestFailure(message: message, file: file, line: line)
    }
}

func expectEqual<T: Equatable>(_ lhs: T, _ rhs: T, _ message: String? = nil, file: String = #file, line: Int = #line) throws {
    if lhs != rhs {
        throw TestFailure(message: message ?? "Expected \(lhs) == \(rhs)", file: file, line: line)
    }
}

func expectNil<T>(_ value: T?, _ message: String = "Expected nil", file: String = #file, line: Int = #line) throws {
    if value != nil {
        throw TestFailure(message: message, file: file, line: line)
    }
}

func unwrap<T>(_ value: T?, _ message: String = "Unexpected nil", file: String = #file, line: Int = #line) throws -> T {
    guard let value else {
        throw TestFailure(message: message, file: file, line: line)
    }
    return value
}

func expectThrows<T>(_ expr: () throws -> T, file: String = #file, line: Int = #line) throws {
    do {
        _ = try expr()
        throw TestFailure(message: "Expected expression to throw", file: file, line: line)
    } catch is TestFailure {
        throw TestFailure(message: "Expected expression to throw", file: file, line: line)
    } catch {
        // Expected
    }
}

@main
struct TestMain {
    static func main() async {
        let tests: [(String, @Sendable () async throws -> Void)] =
            ModelDecodingTests.allTests +
            CLIBridgeTests.allTests +
            JSONLTailTests.allTests

        var passed = 0
        var failed = 0

        for (name, body) in tests {
            do {
                try await body()
                print("PASS  \(name)")
                passed += 1
            } catch {
                fputs("FAIL  \(name): \(error)\n", stderr)
                failed += 1
            }
        }

        print("\nExecuted \(tests.count) tests: \(passed) passed, \(failed) failed.")
        if failed > 0 {
            exit(1)
        }
    }
}
