USE anukrama;

DELIMITER $$

DROP PROCEDURE IF EXISTS anukrama_upgrade_patient_id_fields$$

CREATE PROCEDURE anukrama_upgrade_patient_id_fields()
BEGIN
    DECLARE v_table_count INT DEFAULT 0;
    DECLARE v_required_columns INT DEFAULT 0;
    DECLARE v_pincode_exists INT DEFAULT 0;
    DECLARE v_legacy_pin_code_exists INT DEFAULT 0;
    DECLARE v_guardian_name_exists INT DEFAULT 0;
    DECLARE v_guardian_phone_exists INT DEFAULT 0;
    DECLARE v_unique_index_count INT DEFAULT 0;
    DECLARE v_duplicate_count INT DEFAULT 0;
    DECLARE v_index_name_count INT DEFAULT 0;
    DECLARE v_patients_engine VARCHAR(64);
    DECLARE v_users_engine VARCHAR(64);

    IF DATABASE() IS NULL THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'Select the anukrama database before running this migration.';
    END IF;

    SELECT COUNT(*) INTO v_table_count
    FROM information_schema.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients';
    IF v_table_count = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'The existing patients table was not found; no tables were created.';
    END IF;

    SELECT COUNT(*) INTO v_required_columns
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients'
      AND COLUMN_NAME IN ('patient_id', 'user_id', 'district');
    IF v_required_columns <> 3 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'patients must already contain patient_id, user_id, and district.';
    END IF;

    SELECT ENGINE INTO v_patients_engine
    FROM information_schema.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients';
    SELECT COUNT(*) INTO v_table_count
    FROM information_schema.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'users';
    IF v_table_count = 0 THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'The existing users table was not found.';
    END IF;
    SELECT ENGINE INTO v_users_engine
    FROM information_schema.TABLES
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'users';
    IF v_patients_engine <> 'InnoDB' OR v_users_engine <> 'InnoDB' THEN
        SIGNAL SQLSTATE '45000'
            SET MESSAGE_TEXT = 'The existing patients and users tables must use InnoDB for atomic registration.';
    END IF;

    SELECT COUNT(*) INTO v_pincode_exists
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients'
      AND COLUMN_NAME = 'pincode';
    SELECT COUNT(*) INTO v_legacy_pin_code_exists
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients'
      AND COLUMN_NAME = 'pin_code';
    IF v_pincode_exists = 0 THEN
        IF v_legacy_pin_code_exists > 0 THEN
            ALTER TABLE patients
                CHANGE COLUMN pin_code pincode VARCHAR(6) NULL;
        ELSE
            ALTER TABLE patients
                ADD COLUMN pincode VARCHAR(6) NULL AFTER district;
        END IF;
    END IF;

    SELECT COUNT(*) INTO v_guardian_name_exists
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients'
      AND COLUMN_NAME = 'guardian_name';
    IF v_guardian_name_exists = 0 THEN
        ALTER TABLE patients
            ADD COLUMN guardian_name VARCHAR(100) NULL AFTER pincode;
    END IF;

    SELECT COUNT(*) INTO v_guardian_phone_exists
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'patients'
      AND COLUMN_NAME = 'guardian_phone';
    IF v_guardian_phone_exists = 0 THEN
        ALTER TABLE patients
            ADD COLUMN guardian_phone VARCHAR(15) NULL AFTER guardian_name;
    END IF;

    SELECT COUNT(*) INTO v_unique_index_count
    FROM (
        SELECT INDEX_NAME
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'patients'
          AND NON_UNIQUE = 0
        GROUP BY INDEX_NAME
        HAVING COUNT(*) = 1
           AND MAX(COLUMN_NAME = 'patient_id') = 1
    ) AS patient_id_unique_indexes;

    IF v_unique_index_count = 0 THEN
        SELECT COUNT(*) INTO v_duplicate_count
        FROM (
            SELECT patient_id
            FROM patients
            WHERE patient_id IS NOT NULL
            GROUP BY patient_id
            HAVING COUNT(*) > 1
        ) AS duplicate_patient_ids;
        IF v_duplicate_count > 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Duplicate patient_id values exist; resolve them before adding the unique index.';
        END IF;

        SELECT COUNT(*) INTO v_index_name_count
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'patients'
          AND INDEX_NAME = 'uq_patients_patient_id';
        IF v_index_name_count > 0 THEN
            SIGNAL SQLSTATE '45000'
                SET MESSAGE_TEXT = 'Index name uq_patients_patient_id is already in use by a different index.';
        END IF;

        ALTER TABLE patients
            ADD UNIQUE INDEX uq_patients_patient_id (patient_id);
    END IF;
END$$

CALL anukrama_upgrade_patient_id_fields()$$
DROP PROCEDURE anukrama_upgrade_patient_id_fields$$

DELIMITER ;
