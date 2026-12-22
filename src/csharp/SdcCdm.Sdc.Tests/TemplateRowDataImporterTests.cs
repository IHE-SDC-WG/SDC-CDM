namespace SdcCdm.Tests;

public class TemplateRowDataImporterTests
{
    private const string TemplateVersion = "1.000.000.TEST";
    private const string TemplateId = "Example.Orchard.Survey.1_1.000.000.TEST_sdcFDF";
    private const string ParentCKey = "100.1";
    private const string ChildCKey = "110.1";
    private static string CsvPath =>
        Path.Combine(AppContext.BaseDirectory, "TestData", "synthetic-template-rows.csv");

    [Fact]
    public void ImportTemplateRowData_GivenTrackedFixture_ShouldCreateTemplate()
    {
        using var store = new SdcSqliteStore("SdcCdm.Tests", inMemory: true);
        store.BuildSchema();
        TemplateRowDataImporter.ImportTemplateRowData(store, CsvPath);

        Assert.NotNull(store.FindTemplateSdcClass(TemplateId));
        using var command = store.GetConnection().CreateCommand();
        command.CommandText =
            "SELECT lineage, version FROM sdc.template_sdc "
            + "WHERE sdc_form_design_sdcid = 'Example.Orchard.Survey.1_1.000.000.TEST_sdcFDF'";
        using var reader = command.ExecuteReader();
        Assert.True(reader.Read());
        Assert.Equal("Example.Orchard.Survey.1", reader.GetString(0));
        Assert.Equal(TemplateVersion, reader.GetString(1));
        Assert.True(reader.Read() is false);
    }

    [Fact]
    public void ReimportReusesItemIdsAndPreservesParent()
    {
        using var store = new SdcSqliteStore("SdcCdm.Tests", inMemory: true);
        store.BuildSchema();

        TemplateRowDataImporter.ImportTemplateRowData(store, CsvPath);
        long templateId = store.FindTemplateSdcClass(TemplateId)!.Value;
        long parentId = store.FindTemplateItem(templateId, ParentCKey)!.Value;
        long childId = store.FindTemplateItem(templateId, ChildCKey)!.Value;

        TemplateRowDataImporter.ImportTemplateRowData(store, CsvPath);

        Assert.Equal(templateId, store.FindTemplateSdcClass(TemplateId));
        Assert.Equal(parentId, store.FindTemplateItem(templateId, ParentCKey));
        Assert.Equal(childId, store.FindTemplateItem(templateId, ChildCKey));
        Assert.Equal(parentId, ReadParent(store, childId));
        Assert.Equal(2L, CountItems(store));
    }

    [Fact]
    public void ChildOnlyImportUsesLowestExistingParentIdInItsTemplate()
    {
        using var store = new SdcSqliteStore("SdcCdm.Tests", inMemory: true);
        store.BuildSchema();

        TemplateRowDataImporter.ImportTemplateRowData(store, CsvPath);
        long templateId = store.FindTemplateSdcClass(TemplateId)!.Value;
        long parentId = store.FindTemplateItem(templateId, ParentCKey)!.Value;
        using var duplicate = store.GetConnection().CreateCommand();
        duplicate.CommandText = """
            INSERT INTO sdc.template_item (template_sdc_id, template_item_sdcid)
            VALUES ($templateId, $ckey)
            """;
        duplicate.Parameters.AddWithValue("$templateId", templateId);
        duplicate.Parameters.AddWithValue("$ckey", ParentCKey);
        duplicate.ExecuteNonQuery();

        var fixture = File.ReadAllLines(CsvPath);
        string newChild = fixture[2].Replace(ChildCKey, "111.1", StringComparison.Ordinal);
        ImportRows(store, fixture[0], newChild);

        long newChildId = store.FindTemplateItem(templateId, "111.1")!.Value;
        Assert.Equal(parentId, ReadParent(store, newChildId));
        Assert.Equal(4L, CountItems(store));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void ChildSeenBeforeItsParentIsLinkedWithoutNewRows(bool separateImports)
    {
        using var store = new SdcSqliteStore("SdcCdm.Tests", inMemory: true);
        store.BuildSchema();
        var fixture = File.ReadAllLines(CsvPath);

        if (separateImports)
        {
            ImportRows(store, fixture[0], fixture[2]);
            TemplateRowDataImporter.ImportTemplateRowData(store, CsvPath);
        }
        else
        {
            ImportRows(store, fixture[0], fixture[2], fixture[1]);
        }

        long templateId = store.FindTemplateSdcClass(TemplateId)!.Value;
        long parentId = store.FindTemplateItem(templateId, ParentCKey)!.Value;
        long childId = store.FindTemplateItem(templateId, ChildCKey)!.Value;
        Assert.Equal(parentId, ReadParent(store, childId));
        Assert.Equal(2L, CountItems(store));
    }

    [Fact]
    public void TwoTemplateVersionsCanShareParentAndChildCKeys()
    {
        using var store = new SdcSqliteStore("SdcCdm.Tests", inMemory: true);
        store.BuildSchema();
        var fixture = File.ReadAllLines(CsvPath);
        const string newVersion = "1.000.001.TEST";
        string newParent = fixture[1].Replace(TemplateVersion, newVersion, StringComparison.Ordinal);
        string newChild = fixture[2].Replace(TemplateVersion, newVersion, StringComparison.Ordinal);

        ImportRows(store, fixture[0], fixture[1], newParent, fixture[2], newChild);

        long templateId = store.FindTemplateSdcClass(TemplateId)!.Value;
        long newTemplateId = store.FindTemplateSdcClass(
            TemplateId.Replace(TemplateVersion, newVersion, StringComparison.Ordinal)
        )!.Value;
        long parentId = store.FindTemplateItem(templateId, ParentCKey)!.Value;
        long newParentId = store.FindTemplateItem(newTemplateId, ParentCKey)!.Value;
        Assert.NotEqual(parentId, newParentId);
        long childId = store.FindTemplateItem(templateId, ChildCKey)!.Value;
        long newChildId = store.FindTemplateItem(newTemplateId, ChildCKey)!.Value;
        Assert.NotEqual(childId, newChildId);
        Assert.Equal(parentId, ReadParent(store, childId));
        Assert.Equal(newParentId, ReadParent(store, newChildId));
        Assert.Equal(4L, CountItems(store));
    }

    private static void ImportRows(SdcSqliteStore store, params string[] rows)
    {
        string path = Path.GetTempFileName();
        try
        {
            File.WriteAllLines(path, rows);
            TemplateRowDataImporter.ImportTemplateRowData(store, path);
        }
        finally
        {
            File.Delete(path);
        }
    }

    private static long ReadParent(SdcSqliteStore store, long childId)
    {
        using var command = store.GetConnection().CreateCommand();
        command.CommandText = """
            SELECT parent_template_item_id FROM sdc.template_item WHERE template_item_id = $childId
            """;
        command.Parameters.AddWithValue("$childId", childId);
        return Assert.IsType<long>(command.ExecuteScalar());
    }

    private static long CountItems(SdcSqliteStore store)
    {
        using var command = store.GetConnection().CreateCommand();
        command.CommandText = "SELECT COUNT(*) FROM sdc.template_item";
        return Assert.IsType<long>(command.ExecuteScalar());
    }
}
