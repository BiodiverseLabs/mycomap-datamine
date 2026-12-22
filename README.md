# mycomap-datamine
Open, searchable catalog of public fungal ITS sequence data.

The first piece is [`catalog/`](catalog/README.md): finding public fungal ITS runs, starting with North America.

## Weekly updates

Every Monday, [a workflow](.github/workflows/weekly-catalog.yml) brings the catalog up to date and publishes it as a
[release](https://github.com/BiodiverseLabs/mycomap-datamine/releases). The release notes say which studies are new, which records changed
and which runs were withdrawn. [`catalog/README.md`](catalog/README.md#weekly-update) describes how it works.

- [`papers/`](papers/README.md): linking each study to the papers behind it.
- [`terms/`](terms/README.md): putting what was sampled, habitat, host and location into consistent terms.

## License

The code is under the [BSD 3-Clause license](LICENSE). The data in the releases is under [CC BY 4.0](DATA_LICENSE.md).
