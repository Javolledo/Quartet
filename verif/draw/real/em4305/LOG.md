# Log, 1 January 2027

| Time | |
|---|---|
| 15:46:50 | Start: clone, documents, source of the sigrok decoder |
| 15:50 | The data sheet has been read, and the two programs begin |
| 15:58:44 | **First correct bits on a pin** (model): login and read of the reader, first run. The tag was silent: a jump was missing in its program |
| 15:59 | The reader reads a word. 16:03: the tag answers. Faults found by the tests: the reader of protection bit 14 looked at bit 13, and the record of `protect` showed the merged word |
| 16:07 | The code of the sigrok decoder (`pd.py` with a small stand-in for its library, not `sigrok-cli`) reads a login, ten writes and a protect of the chip: each byte right, parity right |
| 16:11:40 | RTL with two clusters: `reader_reads` and `tag_answers` pass |
| 16:14:20 | **Everything green**: 41 tests on the model, 2 on the RTL. Run in parts, each part once with the final programs |

## Questions that the documents did not answer

- **What does the decoder of sigrok read?** It does not say. Its times only fit the field itself, a square wave with gaps, and not the MOD signal of a front end: with 18 periods on and 23 off as levels it finds no bit. So the chip makes the field.
- **Does `protect` clear bits?** The data sheet does not say. No: the new word is the OR of both (article of Quarkslab on tear-off, 19 November 2020).
- **What does the tag send between a command and its answer?** Not said. The tag of the chip keeps the modulator off. The reader of the chip ignores 16 periods and then finds the first long interval, whatever the level was.
- **Answer to `read` of the password, to an address above 15, to `write` in words 1, 14 and 15?** Not said. Taken as the error pattern, after the pause of 586 us.
- **Which code has the answer to a write of word 4?** The new one: the sheet loads the configuration before the preamble.
- **How long without field until the tag forgets its login?** Not said. 2 ms.
- **Order of the two bits of Delayed ON.** The data sheet lists co12 first: 10 is a quarter of a bit. The decoder of sigrok reads it the other way round. The chip follows the data sheet.
- **Pigeon bit:** co26 on page 7 and co25 on page 13 of the data sheet. Taken: 26, like sigrok.

## What the decoder of sigrok does not show

- Ones at the end of a command, and the fields of a `read`: it only names those of commands with data.
- A command with nine ones in a row: 306 periods of field, and it gives up after 300. Tried with edges made by a script.
- Right names for the configuration: it calls RF/32 "Unused" and reads the last word 12 as 3.

## What the chip could not do

- The tag does not fit in one page: 442 words, so the program memory of the next thread is taken too.
- Its longest way between two periods of the field is over at 190 kHz. The data sheet ends at 150.

## Not tried

A coil or a real tag, the gate-level netlist, and on the RTL anything but one read in each role. `rules.py` passes, but it only looks at `src/`.

# Correction 1, 1 January 2027, 16:23:39 to 16:47

**What failed:** commands without a pause between them. The reader was ready at the last edge that it needs, in the middle of the last bit of an answer, and the next field stop cut that bit. My model of the tag accepted it, and no test looked at that time.

**What changed**

- `reader.s`: after an answer or an error pattern it rests to the end of the last bit, with Delayed ON included, and 16 periods more. Now 217 words.
- `em4305.py`: after an answer that breaks off it waits as long as the longest answer. `send(READ, address)` always takes the 45 bits of the word (`wanted` is gone), or the next command would cut them.
- `models.py` measures from the end of the last bit to the next field stop and reports `AFTER-ANSWER`. `reader_hurries` uses it: five rates, both codes, with and without Delayed ON, after answers with data, preambles and error patterns. Without the rest, `planted_error_hurry` notices it. Measured: 20 periods or more. After an accepted `disable` there is no answer, so nothing to measure.

**Two more faults of the reader, found on the way and corrected**

- `listen` with Delayed ON could begin in a wrong place: if it started less than the advance before a fall, the first interval came out negative and counted as long. Now the first edge only gives a time. `reader_listens_from_anywhere` starts at 32 moments and fails with the old program.
- A `write` of word 4 that the tag refuses left the reader with the new code, deaf to the old one. Now the old one goes on. The error is still `NoAnswer`, not `Refused`, if the two codes differ.

`tag.s` and `reader.v` have not changed. All tests again: 68 on the model and 2 on the RTL pass, and the code of the sigrok decoder reads the same commands as before.
