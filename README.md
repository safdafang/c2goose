# c2goose

Generate [Goose](https://github.com/aardappel/goose) bindings from C headers.

Uses libclang for types and layouts, so the generated records match what the C compiler sees on the target.

Work in progress.

```sh
pip install -e .
c2goose foo.h --name foo -o foo
```
