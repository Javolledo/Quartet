# Never late

```sh
python -m quartet.timing program.s        # options: -D, --pin, --paths
```

It follows every path of the program and gives the clocks left at each timed action and at each `waitt`:

| It says | Meaning |
|---|---|
| proved | No input makes it late |
| CAN BE LATE | With an input that makes it late |
| needs an assumption | It depends on something that the program does not say |
| NOT PROVED | It gave up |

Exit code 0: nothing is open.

Assumptions go next to the instruction, and the report repeats them:

| Comment | Says |
|---|---|
| `;@ r0 = 8..260` | The values that a register can have here |
| `;@ r6 = 0 or 40..90` | One range or another: each one is followed by itself |
| `;@ r5 = kept` | This word of the page still has what the thread stored there, such as the return address of a `call` or one number |
| `;@ r3 = now - 0..50` | The register has a time, so many clocks ago |
| `;@ wait ..90` | This wait ends within 90 clocks |
| `;@ turns 8` | This jump is taken 8 times in a row at most |
| `;@ to a, b` | Where this `jr` or `ret` can go |
| `;@ LU.TXE every 39` | From one time that the flag rises to the next there are 39 clocks or more |
| `;@ LU.TXE is 0` | The flag is 0 here |
| `;@ may be 20 late` | Known and wanted, up to 20 clocks. `;@ may be late`: any time |

`;@ within 38 of LU.TXE` is not an assumption: it is checked. The deadlines of the example programs are in
[`verif/timing/examples.txt`](../verif/timing/examples.txt), and the tests of the tool in [`verif/timing`](../verif/timing).
