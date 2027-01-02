# mycomap-datamine
Open, searchable catalog of public fungal ITS sequence data.

The first piece is [`catalog/`](catalog/README.md): finding public fungal ITS runs, starting with North America.

- [`loci/`](loci/README.md): counting what exists for the other fungal loci, from 18S and 28S to TEF1 and RPB2.
- [`papers/`](papers/README.md): linking each study to the papers behind it.
- [`recover/`](recover/README.md): finding the place of samples whose record does not give one, from papers and their authors.
- [`terms/`](terms/README.md): putting what was sampled, habitat, host and location into consistent terms.
- [`controls/`](controls/README.md): each study's labelled blanks and mock communities, and what was found in them.
- [`ecology/`](ecology/README.md): where each sequence turns up more often than usual, and the lifestyle predicted from its closest relatives.
- [`genbank/`](genbank/README.md): GenBank's fungal ITS records, kept as a source of their own.
- [`specimens/`](specimens/README.md): the variants and other organisms in the raw reads of MycoMap's specimens.
- [`downloads/`](downloads/make.py): makes the full download files, every sequence with its reads in every run, and checks them against the site's counts.
- [`preview/`](preview/README.md): a 5 MB preview of the sequence files, from the pilot. Not for citation or analysis.
- [`site/`](site/README.md): the website, its search and API, and the server it runs on.

## Weekly updates

Every Monday, [a workflow](.github/workflows/weekly-catalog.yml) brings the catalog up to date and publishes it as a
[release](https://github.com/BiodiverseLabs/mycomap-datamine/releases). The release notes say which studies are new, which records changed
and which runs were withdrawn. [`catalog/README.md`](catalog/README.md#weekly-update) describes how it works.

## License

The code is under the [BSD 3-Clause license](LICENSE). The data in the releases and in `preview/` is under [CC BY 4.0](DATA_LICENSE.md).
