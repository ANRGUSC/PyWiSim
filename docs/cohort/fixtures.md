# Cross-language fixture format, version 1

Run the deterministic examples from the checkout root with Python 3.10 or later.

~~~sh
python -B -m examples.cohort.replay
python -B -m examples.cohort.replay sixp-schedule orw-forwarding
~~~

Each `fixtures/cohort/<protocol>.json` contains `version`, `protocol`, and `cases`. A case contains a unique `name`, a map `nodes` of stable IDs to initial local configurations, an `events` list, and a `final` map of node observations to assert. Local configuration receives its node ID from the key.

Each event contains the targeted `node`, its timestamp `at` in integer simulated milliseconds, a protocol `kind`, and any documented operands. Timestamps are nondecreasing. The list order breaks ties. The `expect` field supplies the ordered action list expected immediately after that event. Frame fields carry normalized octets or semantic frame records as documented by their protocol variants. The fixture supplies choices such as wake state, delivery order, and random draws explicitly.

Replay schedules only listed events. A send request does not imply delivery or acknowledgment. A fixture can omit a receive, replay an earlier receive, or supply an old timer token. Final state is observed through the same protocol module that handles the events. Passing replay prints the SHA-256 of each fixture file.

`ProtocolNode` uses the same per-node transition for replay and for the ordinary PyWiSim interface. Replay supplies deterministic timing and explicitly prescribed delivery. A live PyWiSim topology supplies radio deliveries, timer callbacks, and optionally random draws through the protocol's `prepare_event` adapter.
