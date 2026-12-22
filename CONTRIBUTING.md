# Contributing

Contributions are accepted under the same terms as the project: unless you say otherwise, anything
you submit is licensed under the [Apache License 2.0](LICENSE), as described in its section 5. Only
submit work you have the right to license this way.

Open an issue or a pull request against `main`. Before you open a pull request, run:

```bash
python -m pytest -ra
dotnet test src/csharp/SdcCdm.Sdc.Tests
```

Do not commit:

- CAP templates, completed CAP forms, or template exports, other than the two listed in
  [NOTICE.md](NOTICE.md).
- Athena vocabulary files.
- Real patient data. Fixtures must be synthetic.
