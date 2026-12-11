IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'naaccr')
    EXEC('CREATE SCHEMA naaccr');
GO

-- Preserve table object IDs, data, indexes and foreign keys on existing databases.
DECLARE @old_name SYSNAME, @new_name SYSNAME, @qualified_name NVARCHAR(517);
DECLARE dictionary_tables CURSOR LOCAL STATIC READ_ONLY FOR
    SELECT t.name, names.new_name
    FROM sys.tables AS t
    JOIN (VALUES
        (N'DATA_DICTIONARY_VERSION', N'data_dictionary_version'),
        (N'STAGING_SCHEMA', N'staging_schema'),
        (N'SCHEMA_SELECTION_RULE', N'schema_selection_rule'),
        (N'NAACCR_ITEM', N'naaccr_item'),
        (N'NAACCR_ITEM_ALLOWED_CODE', N'naaccr_item_allowed_code'),
        (N'NAACCR_ITEM_REGISTRY_REQUIREMENT', N'naaccr_item_registry_requirement'),
        (N'SCHEMA_ITEM', N'schema_item'),
        (N'REGISTRY', N'registry'),
        (N'SCHEMA_ITEM_REQUIREMENT', N'schema_item_requirement'),
        (N'SCHEMA_ITEM_CODE', N'schema_item_code'),
        (N'STAGING_TABLE', N'staging_table'),
        (N'STAGING_TABLE_COLUMN', N'staging_table_column'),
        (N'STAGING_TABLE_ROW', N'staging_table_row'),
        (N'SCHEMA_INVOLVED_TABLE', N'schema_involved_table')
    ) AS names(old_name, new_name)
      ON t.name COLLATE Latin1_General_100_BIN2 = names.old_name
    WHERE t.schema_id = SCHEMA_ID(N'naaccr');

OPEN dictionary_tables;
FETCH NEXT FROM dictionary_tables INTO @old_name, @new_name;
WHILE @@FETCH_STATUS = 0
BEGIN
    SET @qualified_name = N'naaccr.' + QUOTENAME(@old_name);
    EXEC sys.sp_rename @objname = @qualified_name, @newname = @new_name, @objtype = N'OBJECT';
    FETCH NEXT FROM dictionary_tables INTO @old_name, @new_name;
END
CLOSE dictionary_tables;
DEALLOCATE dictionary_tables;
GO

IF OBJECT_ID('naaccr.data_dictionary_version', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.data_dictionary_version
    (
        dd_version_id INT IDENTITY(1,1) PRIMARY KEY,
        algorithm NVARCHAR(255) NOT NULL,
        version NVARCHAR(255) NOT NULL,
        naaccr_version NVARCHAR(255),
        valid_start_date DATE,
        valid_end_date DATE,
        is_current BIT NOT NULL DEFAULT 1,
        source_api NVARCHAR(512),
        loaded_at DATETIME2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
        CONSTRAINT UQ_dd_version UNIQUE (algorithm, version)
    );
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.data_dictionary_version')
      AND name = 'idx_dd_version_current_algorithm'
)
BEGIN
    ;WITH ranked_current AS
    (
        SELECT is_current,
               ROW_NUMBER() OVER (
                   PARTITION BY algorithm ORDER BY dd_version_id DESC
               ) AS current_rank
        FROM naaccr.data_dictionary_version
        WHERE is_current = 1
    )
    UPDATE ranked_current SET is_current = 0 WHERE current_rank > 1;

    CREATE UNIQUE INDEX idx_dd_version_current_algorithm
        ON naaccr.data_dictionary_version(algorithm)
        WHERE is_current = 1;
END
GO

IF OBJECT_ID('naaccr.staging_schema', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.staging_schema
    (
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        schema_id NVARCHAR(255) NOT NULL,
        schema_name NVARCHAR(255),
        PRIMARY KEY (dd_version_id, schema_id_number),
        CONSTRAINT FK_staging_schema_version FOREIGN KEY (dd_version_id)
            REFERENCES naaccr.data_dictionary_version(dd_version_id)
    );
END
GO

IF OBJECT_ID('naaccr.schema_selection_rule', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.schema_selection_rule
    (
        schema_selection_rule_id BIGINT IDENTITY(1,1) PRIMARY KEY,
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        site NVARCHAR(MAX),
        histology NVARCHAR(MAX),
        behavior NVARCHAR(MAX),
        sex_at_birth NVARCHAR(MAX),
        discriminator_1 NVARCHAR(MAX),
        discriminator_2 NVARCHAR(MAX),
        year_dx NVARCHAR(MAX),
        CONSTRAINT FK_schema_selection_rule_schema FOREIGN KEY
            (dd_version_id, schema_id_number)
            REFERENCES naaccr.staging_schema(dd_version_id, schema_id_number)
    );
END
GO

IF COL_LENGTH('naaccr.schema_selection_rule', 'schema_selection_rule_id') IS NULL
   AND COL_LENGTH('naaccr.schema_selection_rule', 'id') IS NOT NULL
BEGIN
    EXEC sp_rename
        'naaccr.schema_selection_rule.id',
        'schema_selection_rule_id',
        'COLUMN';
END
GO

IF OBJECT_ID('naaccr.naaccr_item', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.naaccr_item
    (
        dd_version_id INT NOT NULL,
        item_num INT NOT NULL,
        name NVARCHAR(255),
        xml_id NVARCHAR(255),
        unit NVARCHAR(50),
        decimal_places INT,
        data_type NVARCHAR(50),
        [length] INT,
        -- No NAACCR-published source supplies padding, alignment, or trim. These
        -- fields existed only in the fixed-column layouts retired after v18.
        padding NVARCHAR(50),
        alignment NVARCHAR(50),
        trim NVARCHAR(50),
        section NVARCHAR(255),
        parent_xml_element NVARCHAR(255),
        record_types NVARCHAR(MAX),
        alternate_names NVARCHAR(MAX),
        source_of_standard NVARCHAR(255),
        allowable_values NVARCHAR(MAX),
        code_description NVARCHAR(MAX),
        code_note NVARCHAR(MAX),
        item_format NVARCHAR(MAX),
        description NVARCHAR(MAX),
        rationale NVARCHAR(MAX),
        general_notes NVARCHAR(MAX),
        clarification NVARCHAR(MAX),
        version_implemented NVARCHAR(50),
        year_implemented INT,
        version_retired NVARCHAR(50),
        year_retired INT,
        date_created NVARCHAR(64),
        date_modified NVARCHAR(64),
        PRIMARY KEY (dd_version_id, item_num),
        CONSTRAINT FK_naaccr_item_version FOREIGN KEY (dd_version_id)
            REFERENCES naaccr.data_dictionary_version(dd_version_id)
    );
END
GO

IF COL_LENGTH('naaccr.naaccr_item', 'record_types') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD record_types NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'alternate_names') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD alternate_names NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'source_of_standard') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD source_of_standard NVARCHAR(255) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'allowable_values') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD allowable_values NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'code_description') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD code_description NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'code_note') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD code_note NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'item_format') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD item_format NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'description') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD description NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'rationale') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD rationale NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'general_notes') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD general_notes NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'clarification') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD clarification NVARCHAR(MAX) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'version_implemented') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD version_implemented NVARCHAR(50) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'year_implemented') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD year_implemented INT NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'version_retired') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD version_retired NVARCHAR(50) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'year_retired') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD year_retired INT NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'date_created') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD date_created NVARCHAR(64) NULL;
IF COL_LENGTH('naaccr.naaccr_item', 'date_modified') IS NULL
    ALTER TABLE naaccr.naaccr_item ADD date_modified NVARCHAR(64) NULL;
GO

IF OBJECT_ID('naaccr.naaccr_item_allowed_code', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.naaccr_item_allowed_code
    (
        dd_version_id INT NOT NULL,
        item_num INT NOT NULL,
        code_seq INT NOT NULL,
        code NVARCHAR(255) NOT NULL,
        description NVARCHAR(MAX),
        PRIMARY KEY (dd_version_id, item_num, code_seq),
        CONSTRAINT FK_naaccr_item_allowed_code_item FOREIGN KEY
            (dd_version_id, item_num)
            REFERENCES naaccr.naaccr_item(dd_version_id, item_num)
    );
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.naaccr_item_allowed_code')
      AND name = 'idx_naaccr_item_allowed_code_lookup'
)
BEGIN
    CREATE INDEX idx_naaccr_item_allowed_code_lookup
        ON naaccr.naaccr_item_allowed_code(dd_version_id, item_num, code);
END
GO

IF OBJECT_ID('naaccr.naaccr_item_registry_requirement', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.naaccr_item_registry_requirement
    (
        dd_version_id INT NOT NULL,
        item_num INT NOT NULL,
        registry_code NVARCHAR(50) NOT NULL,
        collect_status NVARCHAR(255) NOT NULL,
        PRIMARY KEY (dd_version_id, item_num, registry_code),
        CONSTRAINT FK_naaccr_item_registry_requirement_item FOREIGN KEY
            (dd_version_id, item_num)
            REFERENCES naaccr.naaccr_item(dd_version_id, item_num)
    );
END
GO

IF OBJECT_ID('naaccr.schema_item', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.schema_item
    (
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        item_num INT NOT NULL,
        item_role NVARCHAR(20) NOT NULL DEFAULT 'input',
        used_for_staging BIT NOT NULL DEFAULT 0,
        default_value NVARCHAR(255),
        description NVARCHAR(MAX),
        rationale NVARCHAR(MAX),
        additional_info NVARCHAR(MAX),
        table_notes NVARCHAR(MAX),
        coding_guidelines NVARCHAR(MAX),
        PRIMARY KEY (dd_version_id, schema_id_number, item_num),
        CONSTRAINT FK_schema_item_schema FOREIGN KEY
            (dd_version_id, schema_id_number)
            REFERENCES naaccr.staging_schema(dd_version_id, schema_id_number),
        CONSTRAINT FK_schema_item_naaccr FOREIGN KEY (dd_version_id, item_num)
            REFERENCES naaccr.naaccr_item(dd_version_id, item_num)
    );
END
GO

IF OBJECT_ID('naaccr.registry', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.registry
    (
        id SMALLINT IDENTITY(1,1) PRIMARY KEY,
        code NVARCHAR(50) NOT NULL UNIQUE,
        name NVARCHAR(255) NOT NULL
    );
END
GO

IF OBJECT_ID('naaccr.schema_item_requirement', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.schema_item_requirement
    (
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        item_num INT NOT NULL,
        registry_id SMALLINT NOT NULL,
        is_required BIT NOT NULL,
        PRIMARY KEY (dd_version_id, schema_id_number, item_num, registry_id),
        CONSTRAINT FK_schema_item_req_registry FOREIGN KEY (registry_id)
            REFERENCES naaccr.registry(id),
        CONSTRAINT FK_schema_item_req_item FOREIGN KEY
            (dd_version_id, schema_id_number, item_num)
            REFERENCES naaccr.schema_item(dd_version_id, schema_id_number, item_num)
    );
END
GO

IF OBJECT_ID('naaccr.schema_item_code', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.schema_item_code
    (
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        item_num INT NOT NULL,
        code NVARCHAR(255) NOT NULL,
        description NVARCHAR(MAX),
        PRIMARY KEY (dd_version_id, schema_id_number, item_num, code),
        CONSTRAINT FK_schema_item_code_item FOREIGN KEY
            (dd_version_id, schema_id_number, item_num)
            REFERENCES naaccr.schema_item(dd_version_id, schema_id_number, item_num)
    );
END
GO

IF OBJECT_ID('naaccr.staging_table', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.staging_table
    (
        dd_version_id INT NOT NULL,
        table_key NVARCHAR(255) NOT NULL,
        name NVARCHAR(255),
        title NVARCHAR(MAX),
        subtitle NVARCHAR(MAX),
        description NVARCHAR(MAX),
        notes NVARCHAR(MAX),
        coding_guidelines NVARCHAR(MAX),
        PRIMARY KEY (dd_version_id, table_key),
        CONSTRAINT FK_staging_table_version FOREIGN KEY (dd_version_id)
            REFERENCES naaccr.data_dictionary_version(dd_version_id)
    );
END
GO

IF OBJECT_ID('naaccr.staging_table_column', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.staging_table_column
    (
        dd_version_id INT NOT NULL,
        table_key NVARCHAR(255) NOT NULL,
        col_index INT NOT NULL,
        col_key NVARCHAR(255),
        col_name NVARCHAR(255),
        col_type NVARCHAR(50),
        col_source NVARCHAR(255),
        PRIMARY KEY (dd_version_id, table_key, col_index),
        CONSTRAINT FK_staging_table_column_table FOREIGN KEY
            (dd_version_id, table_key)
            REFERENCES naaccr.staging_table(dd_version_id, table_key)
    );
END
GO

IF OBJECT_ID('naaccr.staging_table_row', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.staging_table_row
    (
        dd_version_id INT NOT NULL,
        table_key NVARCHAR(255) NOT NULL,
        row_index INT NOT NULL,
        cells NVARCHAR(MAX),
        PRIMARY KEY (dd_version_id, table_key, row_index),
        CONSTRAINT FK_staging_table_row_table FOREIGN KEY
            (dd_version_id, table_key)
            REFERENCES naaccr.staging_table(dd_version_id, table_key)
    );
END
GO

IF OBJECT_ID('naaccr.schema_involved_table', 'U') IS NULL
BEGIN
    CREATE TABLE naaccr.schema_involved_table
    (
        dd_version_id INT NOT NULL,
        schema_id_number NVARCHAR(255) NOT NULL,
        table_key NVARCHAR(255) NOT NULL,
        PRIMARY KEY (dd_version_id, schema_id_number, table_key),
        CONSTRAINT FK_involved_table_schema FOREIGN KEY
            (dd_version_id, schema_id_number)
            REFERENCES naaccr.staging_schema(dd_version_id, schema_id_number),
        CONSTRAINT FK_involved_table_table FOREIGN KEY
            (dd_version_id, table_key)
            REFERENCES naaccr.staging_table(dd_version_id, table_key)
    );
END
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.schema_selection_rule')
      AND name = 'idx_selection_schema'
)
    CREATE INDEX idx_selection_schema
        ON naaccr.schema_selection_rule(dd_version_id, schema_id_number);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.schema_item')
      AND name = 'idx_item_schema'
)
    CREATE INDEX idx_item_schema
        ON naaccr.schema_item(dd_version_id, schema_id_number);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.schema_item_requirement')
      AND name = 'idx_req_schema_item'
)
    CREATE INDEX idx_req_schema_item
        ON naaccr.schema_item_requirement(dd_version_id, schema_id_number, item_num);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE object_id = OBJECT_ID('naaccr.schema_item_code')
      AND name = 'idx_code_schema_item'
)
    CREATE INDEX idx_code_schema_item
        ON naaccr.schema_item_code(dd_version_id, schema_id_number, item_num);
GO
